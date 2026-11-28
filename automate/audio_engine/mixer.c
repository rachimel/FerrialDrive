/* 원본 PCM은 Python 샘플 뱅크가 소유하고 재생 위치와 피치는 음성마다 관리한다. */
#define STB_VORBIS_HEADER_ONLY
#include "stb_vorbis.c"
#define MA_NO_RESOURCE_MANAGER
#define MINIAUDIO_IMPLEMENTATION
#include "miniaudio.h"
#undef STB_VORBIS_HEADER_ONLY
#include "stb_vorbis.c"
#include <stdlib.h>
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

ma_engine* fd_open(int offline) {
    ma_engine_config config = ma_engine_config_init();
    config.channels = 2;
    config.sampleRate = 44100;
    config.periodSizeInFrames = offline ? 0 : 1024;
    config.noDevice = offline;
    ma_engine* engine = calloc(1, sizeof(*engine));
    if (engine && ma_engine_init(&config, engine) != MA_SUCCESS) {
        free(engine);
        return NULL;
    }
    return engine;
}

void fd_close(ma_engine* engine) {
    ma_engine_uninit(engine);
    free(engine);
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
