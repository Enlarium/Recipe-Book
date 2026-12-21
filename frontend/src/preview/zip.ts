// Reads entries out of a zip file (xlsx and docx are zips of XML parts), with
// the browser's own DecompressionStream: no library.
//
// Every byte inflated counts against one budget per file, measured as it is
// produced rather than taken from the sizes the file claims, so a
// decompression bomb stops at the limit.

export class PreviewError extends Error {}

interface Entry {
  method: number;
  compressedSize: number;
  localOffset: number;
}

const DAMAGED = "This file is damaged or not really an Office file";

export class Zip {
  private entries = new Map<string, Entry>();
  private view: DataView;

  /** ``budget``: the most bytes all reads together may inflate to. */
  constructor(private data: Uint8Array, private budget: number) {
    this.view = new DataView(data.buffer, data.byteOffset, data.byteLength);
    const v = this.view;
    let eocd = -1;
    for (let i = data.length - 22; i >= Math.max(0, data.length - 22 - 0xffff); i--) {
      if (v.getUint32(i, true) === 0x06054b50) {
        eocd = i;
        break;
      }
    }
    if (eocd < 0) throw new PreviewError(DAMAGED);
    const count = v.getUint16(eocd + 10, true);
    let p = v.getUint32(eocd + 16, true);
    const names = new TextDecoder();
    for (let k = 0; k < count; k++) {
      if (p + 46 > data.length || v.getUint32(p, true) !== 0x02014b50) throw new PreviewError(DAMAGED);
      const flags = v.getUint16(p + 8, true);
      const method = v.getUint16(p + 10, true);
      const compressedSize = v.getUint32(p + 20, true);
      const nameLen = v.getUint16(p + 28, true);
      const extraLen = v.getUint16(p + 30, true);
      const commentLen = v.getUint16(p + 32, true);
      const localOffset = v.getUint32(p + 42, true);
      const name = names.decode(data.subarray(p + 46, p + 46 + nameLen));
      if (flags & 1) throw new PreviewError("This file is password-protected");
      this.entries.set(name.replace(/^\//, ""), { method, compressedSize, localOffset });
      p += 46 + nameLen + extraLen + commentLen;
    }
  }

  has(name: string): boolean {
    return this.entries.has(name);
  }

  /** The entry as text, or null when the zip has no such entry. */
  async text(name: string): Promise<string | null> {
    const bytes = await this.bytes(name);
    return bytes && new TextDecoder().decode(bytes);
  }

  async bytes(name: string): Promise<Uint8Array | null> {
    const e = this.entries.get(name);
    if (!e) return null;
    const v = this.view;
    const at = e.localOffset;
    if (at + 30 > this.data.length || v.getUint32(at, true) !== 0x04034b50) throw new PreviewError(DAMAGED);
    const start = at + 30 + v.getUint16(at + 26, true) + v.getUint16(at + 28, true);
    const raw = this.data.subarray(start, start + e.compressedSize);
    if (raw.length !== e.compressedSize) throw new PreviewError(DAMAGED);
    if (e.method === 0) return this.spend(raw);
    if (e.method !== 8) throw new PreviewError("This file uses a compression the preview can't read");
    const reader = new Blob([raw as BlobPart]).stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
    const chunks: Uint8Array[] = [];
    let total = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        this.spend(value);
        chunks.push(value);
        total += value.length;
      }
    } catch (err) {
      await reader.cancel().catch(() => {});
      throw err instanceof PreviewError ? err : new PreviewError(DAMAGED);
    }
    const out = new Uint8Array(total);
    let o = 0;
    for (const c of chunks) {
      out.set(c, o);
      o += c.length;
    }
    return out;
  }

  private spend(bytes: Uint8Array): Uint8Array {
    this.budget -= bytes.length;
    if (this.budget < 0) throw new PreviewError("This file is too large to preview");
    return bytes;
  }
}
