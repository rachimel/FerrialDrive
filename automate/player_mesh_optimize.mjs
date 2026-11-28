import { readFile, writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";

const [, , modulePath, requestPath, resultPath, binaryPath] = process.argv;
const { MeshoptSimplifier: optimizer } = await import(pathToFileURL(modulePath));
await optimizer.ready;
const request = JSON.parse(await readFile(requestPath, "utf8"));
const payload = await readFile(binaryPath);
const blocks = [];
const results = [];
let offset = 0;

function slices(row) {
    const bytes = payload.buffer.slice(payload.byteOffset + row[0], payload.byteOffset + row[0] + row[1]);
    return bytes;
}

function components(indices, positions, joints) {
    const remap = optimizer.generatePositionRemap(positions, 3);
    const parents = new Uint32Array(positions.length / 3);
    for (let i = 0; i < parents.length; i++) parents[i] = i;
    function find(index) {
        while (parents[index] !== index) {
            parents[index] = parents[parents[index]];
            index = parents[index];
        }
        return index;
    }
    const locks = new Uint8Array(parents.length);
    for (let i = 0; i < indices.length; i += 3) {
        const a = indices[i], b = indices[i + 1], c = indices[i + 2];
        const root = find(remap[a]);
        parents[find(remap[b])] = root;
        parents[find(remap[c])] = root;
        if (joints[a] !== joints[b] || joints[b] !== joints[c]) {
            locks[a] = locks[b] = locks[c] = 1;
        }
    }
    const owner = new Map();
    for (let i = 0; i < parents.length; i++) {
        const first = owner.get(remap[i]);
        if (first === undefined) owner.set(remap[i], i);
        else if (joints[first] !== joints[i]) locks[first] = locks[i] = 1;
    }
    const groups = new Map();
    for (let i = 0; i < indices.length; i += 3) {
        const key = find(remap[indices[i]]);
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(indices[i], indices[i + 1], indices[i + 2]);
    }
    return [groups, locks];
}

for (const row of request.parts) {
    const indices = new Uint32Array(slices(row.indices));
    const positions = new Float32Array(slices(row.positions));
    const attributes = new Float32Array(slices(row.attributes));
    const joints = new Uint32Array(slices(row.joints));
    const [islands, locks] = components(indices, positions, joints);
    const output = [];
    let maxError = 0;
    for (const group of islands.values()) {
        const source = new Uint32Array(group);
        const target = Math.max(12, Math.floor(group.length / 3 * request.ratio) * 3);
        if (target >= group.length) {
            output.push(Buffer.from(source.buffer));
            continue;
        }
        const [reduced, error] = optimizer.simplifyWithAttributes(
            source, positions, 3, attributes, request.weights.length, request.weights, locks,
            target, request.error, ["Sparse", "ErrorAbsolute", "Permissive"]);
        const keep = reduced.length >= 3 ? reduced : source;
        maxError = Math.max(maxError, error);
        output.push(Buffer.from(keep.buffer, keep.byteOffset, keep.byteLength));
    }
    const reduced = Buffer.concat(output);
    blocks.push(reduced);
    results.push({ offset, bytes: reduced.length, islands: islands.size, max_error: maxError });
    offset += reduced.length;
}

await writeFile(resultPath, JSON.stringify(results));
await writeFile(resultPath + ".bin", Buffer.concat(blocks));
