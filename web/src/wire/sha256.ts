/** Bounded synchronous SHA-256 for exact imported schedule UTF-8 bytes.
 * Original implementation of FIPS 180-4 §§4.1.2, 4.2.2, 5, 6.2.2:
 * https://nvlpubs.nist.gov/nistpubs/fips/nist.fips.180-4.pdf
 * This supplies a pure validation hook; it creates no credential or authority.
 */
import { codePointLength, WireError } from "./json";

const MAX_CODE_POINTS = 65536;
const K = Uint32Array.of(
    0x428a2f98,
    0x71374491,
    0xb5c0fbcf,
    0xe9b5dba5,
    0x3956c25b,
    0x59f111f1,
    0x923f82a4,
    0xab1c5ed5,
    0xd807aa98,
    0x12835b01,
    0x243185be,
    0x550c7dc3,
    0x72be5d74,
    0x80deb1fe,
    0x9bdc06a7,
    0xc19bf174,
    0xe49b69c1,
    0xefbe4786,
    0x0fc19dc6,
    0x240ca1cc,
    0x2de92c6f,
    0x4a7484aa,
    0x5cb0a9dc,
    0x76f988da,
    0x983e5152,
    0xa831c66d,
    0xb00327c8,
    0xbf597fc7,
    0xc6e00bf3,
    0xd5a79147,
    0x06ca6351,
    0x14292967,
    0x27b70a85,
    0x2e1b2138,
    0x4d2c6dfc,
    0x53380d13,
    0x650a7354,
    0x766a0abb,
    0x81c2c92e,
    0x92722c85,
    0xa2bfe8a1,
    0xa81a664b,
    0xc24b8b70,
    0xc76c51a3,
    0xd192e819,
    0xd6990624,
    0xf40e3585,
    0x106aa070,
    0x19a4c116,
    0x1e376c08,
    0x2748774c,
    0x34b0bcb5,
    0x391c0cb3,
    0x4ed8aa4a,
    0x5b9cca4f,
    0x682e6ff3,
    0x748f82ee,
    0x78a5636f,
    0x84c87814,
    0x8cc70208,
    0x90befffa,
    0xa4506ceb,
    0xbef9a3f7,
    0xc67178f2,
);
function word(values: Uint32Array, index: number): number {
    const value = values[index];
    if (value === undefined) throw new WireError("bounds");
    return value;
}
function rotate(value: number, shift: number): number {
    return (value >>> shift) | (value << (32 - shift));
}
export function sha256Utf8(source: string): string {
    // Validate scalars before TextEncoder can replace an unpaired surrogate.
    if (
        source.length > MAX_CODE_POINTS * 2 ||
        codePointLength(source) > MAX_CODE_POINTS
    )
        throw new WireError("bounds");
    const bytes = new TextEncoder().encode(source);
    const padded = new Uint8Array(Math.ceil((bytes.length + 9) / 64) * 64);
    padded.set(bytes);
    padded[bytes.length] = 0x80;
    const view = new DataView(padded.buffer);
    view.setBigUint64(padded.length - 8, BigInt(bytes.length) * 8n, false);
    const state = Uint32Array.of(
        0x6a09e667,
        0xbb67ae85,
        0x3c6ef372,
        0xa54ff53a,
        0x510e527f,
        0x9b05688c,
        0x1f83d9ab,
        0x5be0cd19,
    );
    const words = new Uint32Array(64);
    for (let offset = 0; offset < padded.length; offset += 64) {
        for (let index = 0; index < 16; index++)
            words[index] = view.getUint32(offset + index * 4, false);
        for (let index = 16; index < 64; index++) {
            const before = word(words, index - 15),
                previous = word(words, index - 2);
            const sigma0 =
                rotate(before, 7) ^ rotate(before, 18) ^ (before >>> 3);
            const sigma1 =
                rotate(previous, 17) ^ rotate(previous, 19) ^ (previous >>> 10);
            words[index] =
                (word(words, index - 16) +
                    sigma0 +
                    word(words, index - 7) +
                    sigma1) >>>
                0;
        }
        let a = word(state, 0),
            b = word(state, 1),
            c = word(state, 2),
            d = word(state, 3),
            e = word(state, 4),
            f = word(state, 5),
            g = word(state, 6),
            h = word(state, 7);
        for (let index = 0; index < 64; index++) {
            const sum1 = rotate(e, 6) ^ rotate(e, 11) ^ rotate(e, 25);
            const choose = (e & f) ^ (~e & g);
            const first =
                (h + sum1 + choose + word(K, index) + word(words, index)) >>> 0;
            const sum0 = rotate(a, 2) ^ rotate(a, 13) ^ rotate(a, 22);
            const majority = (a & b) ^ (a & c) ^ (b & c);
            const second = (sum0 + majority) >>> 0;
            h = g;
            g = f;
            f = e;
            e = (d + first) >>> 0;
            d = c;
            c = b;
            b = a;
            a = (first + second) >>> 0;
        }
        for (const [index, value] of [a, b, c, d, e, f, g, h].entries())
            state[index] = (word(state, index) + value) >>> 0;
    }
    return Array.from(state, (value) =>
        value.toString(16).padStart(8, "0"),
    ).join("");
}
