/* 원본 PCM은 Python 샘플 뱅크가 소유하고 재생 위치와 피치는 음성마다 관리한다. */
#define STB_VORBIS_HEADER_ONLY
#include "stb_vorbis.c"
#define MA_NO_RESOURCE_MANAGER
#define MINIAUDIO_IMPLEMENTATION
#include "miniaudio.h"
#undef STB_VORBIS_HEADER_ONLY
#include "stb_vorbis.c"
#include <stdlib.h>
#include <math.h>
#include "music_stream.h"

typedef struct {
    ma_sound sound;
    ma_audio_buffer_ref source;
} fd_voice;

void* fd_decode(const void* encoded, size_t size, ma_uint64* frames) {
    ma_decoder_config config = ma_decoder_config_init(ma_format_s16, 2, 44100);
    void* pcm = NULL;
    if (ma_decode_memory(encoded, size, &config, frames, &pcm) != MA_SUCCESS) return NULL;
    return pcm;
}

void fd_free_sample(void* sample) {
    ma_free(sample, NULL);
}

/* 최종 출력 리미터: 여러 효과음이 겹쳐 합이 한계를 넘는 순간만 미리 눌러 하드 클리핑을 막는다.
   앞쪽 FD_LOOKAHEAD 프레임 안의 최소 필요 게인을 같은 길이로 이동평균해 피크 시점에 이미 내려가 있게 한다.
   출력은 FD_LOOKAHEAD 프레임(약 2ms) 늦어진다. 상태는 오디오 스레드(onProcess)에서만 읽고 쓴다. */
#define FD_LOOKAHEAD 88
#define FD_WINDOW (FD_LOOKAHEAD + 1)
#define FD_CEILING 0.98f
#define FD_RELEASE_SECONDS 0.06f

typedef struct {
    float delay[FD_WINDOW * 2];     /* 입력 프레임 지연선(스테레오) */
    float need[FD_WINDOW];          /* 입력 프레임별 필요 게인 */
    float minimum[FD_WINDOW];       /* 구간 최소 게인(이동평균 대상) */
    long long deque[FD_WINDOW];     /* 구간 최소용 단조 큐(절대 프레임 번호) */
    int head, count, position;
    long long frame;
    double sum;
    float gain, recover;
} fd_limiter;

typedef struct {
    ma_engine engine;               /* 첫 멤버: Python은 ma_engine*로 다룬다. */
    fd_limiter limiter;
} fd_output;

static void fd_limit(void* user, float* frames, ma_uint64 frameCount) {
    fd_limiter* l = user;
    for (ma_uint64 i = 0; i < frameCount; i++) {
        float left = frames[i * 2], right = frames[i * 2 + 1];
        float peak = fabsf(left) > fabsf(right) ? fabsf(left) : fabsf(right);
        int slot = (int)(l->frame % FD_WINDOW);
        float delayed_left = l->delay[slot * 2], delayed_right = l->delay[slot * 2 + 1];
        l->delay[slot * 2] = left;
        l->delay[slot * 2 + 1] = right;
        /* 단조 큐로 최근 FD_WINDOW 입력의 최소 필요 게인을 구한다. 이 값은 FD_LOOKAHEAD 앞 출력 프레임의 앞쪽 최소다.
           같은 칸을 덮어쓰기 전에 구간을 벗어난 항목을 먼저 뺀다. */
        while (l->count && l->deque[l->head] <= l->frame - FD_WINDOW) {
            l->head = (l->head + 1) % FD_WINDOW;
            l->count--;
        }
        float need = peak > FD_CEILING ? FD_CEILING / peak : 1.0f;
        while (l->count && l->need[l->deque[(l->head + l->count - 1) % FD_WINDOW] % FD_WINDOW] >= need) l->count--;
        l->need[slot] = need;
        l->deque[(l->head + l->count) % FD_WINDOW] = l->frame;
        l->count++;
        float window_min = l->need[l->deque[l->head] % FD_WINDOW];
        l->sum += window_min - l->minimum[slot];
        l->minimum[slot] = window_min;
        float wanted = (float)(l->sum / FD_WINDOW);
        l->gain = wanted < l->gain ? wanted : l->gain + (wanted - l->gain) * l->recover;
        frames[i * 2] = delayed_left * l->gain;
        frames[i * 2 + 1] = delayed_right * l->gain;
        l->frame++;
    }
}

ma_engine* fd_open(int offline) {
    fd_output* output = calloc(1, sizeof(*output));
    if (!output) return NULL;
    fd_limiter* l = &output->limiter;
    for (int i = 0; i < FD_WINDOW; i++) l->need[i] = l->minimum[i] = 1.0f;
    l->sum = FD_WINDOW;
    l->gain = 1.0f;
    l->recover = 1.0f - expf(-1.0f / (FD_RELEASE_SECONDS * 44100.0f));
    ma_engine_config config = ma_engine_config_init();
    config.channels = 2;
    config.sampleRate = 44100;
    config.periodSizeInFrames = offline ? 0 : 1024;
    config.noDevice = offline;
    config.onProcess = fd_limit;
    config.pProcessUserData = l;
    if (ma_engine_init(&config, &output->engine) != MA_SUCCESS) {
        free(output);
        return NULL;
    }
    return &output->engine;
}

void fd_close(ma_engine* engine) {
    ma_engine_uninit(engine);
    free((fd_output*)engine);
}

void fd_release(fd_voice* voice) {
    ma_sound_uninit(&voice->sound);
    ma_audio_buffer_ref_uninit(&voice->source);
    free(voice);
}

fd_voice* fd_play(ma_engine* engine, const void* pcm, ma_uint64 frames,
                  float pitch, float gain, int loop, unsigned int fade_ms) {
    fd_voice* voice = calloc(1, sizeof(*voice));
    if (!voice) return NULL;
    if (ma_audio_buffer_ref_init(ma_format_s16, 2, pcm, frames, &voice->source) != MA_SUCCESS) {
        free(voice);
        return NULL;
    }
    voice->source.sampleRate = 44100;
    if (ma_sound_init_from_data_source(engine, &voice->source, MA_SOUND_FLAG_NO_SPATIALIZATION,
                                       NULL, &voice->sound) != MA_SUCCESS) {
        ma_audio_buffer_ref_uninit(&voice->source);
        free(voice);
        return NULL;
    }
    ma_sound_set_pitch(&voice->sound, pitch);
    ma_sound_set_volume(&voice->sound, gain);
    ma_sound_set_looping(&voice->sound, loop);
    if (fade_ms) ma_sound_set_fade_in_milliseconds(&voice->sound, 0, 1, fade_ms);
    if (ma_sound_start(&voice->sound) != MA_SUCCESS) {
        fd_release(voice);
        return NULL;
    }
    return voice;
}

int fd_playing(fd_voice* voice) {
    return ma_sound_is_playing(&voice->sound) && !ma_sound_at_end(&voice->sound);
}

void fd_volume(fd_voice* voice, float gain) {
    ma_sound_set_volume(&voice->sound, gain);
}

void fd_fade_out(fd_voice* voice, unsigned int ms) {
    ma_sound_stop_with_fade_in_milliseconds(&voice->sound, ms);
}

int fd_render(ma_engine* engine, ma_int16* output, unsigned int frames) {
    float buffer[1024 * 2];
    while (frames) {
        ma_uint64 count = frames > 1024 ? 1024 : frames;
        ma_uint64 read = 0;
        ma_result result = ma_engine_read_pcm_frames(engine, buffer, count, &read);
        if (result != MA_SUCCESS && result != MA_AT_END)
            return 0;
        ma_silence_pcm_frames(buffer + read * 2, count - read, ma_format_f32, 2);
        ma_pcm_convert(output, ma_format_s16, buffer, ma_format_f32, count * 2, ma_dither_mode_none);
        output += count * 2;
        frames -= (unsigned int)count;
    }
    return 1;
}
