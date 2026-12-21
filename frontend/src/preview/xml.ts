// A small XML reader for the parts of Office files the viewer needs.
//
// It builds a plain tree and nothing else: no DTDs, no entity definitions, no
// external references, so a hostile file can't make it fetch or expand
// anything. Namespace prefixes are dropped (w:p -> p, r:id -> id), which is
// safe for the WordprocessingML and SpreadsheetML elements read here.
// It works without the DOM, so the tests run under Node.

export interface XmlNode {
  name: string;
  attrs: Record<string, string>;
  children: XmlNode[];
  /** Text directly inside this element (not inside its children). */
  text: string;
}

export class XmlError extends Error {}

const ENTITIES: Record<string, string> = { lt: "<", gt: ">", amp: "&", quot: '"', apos: "'" };

function decode(s: string): string {
  if (!s.includes("&")) return s;
  return s.replace(/&(#x[0-9a-fA-F]+|#[0-9]+|[a-zA-Z]+);/g, (whole, ref: string) => {
    if (ref[0] === "#") {
      const code = ref[1] === "x" ? parseInt(ref.slice(2), 16) : parseInt(ref.slice(1), 10);
      return code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : "\ufffd";
    }
    return ENTITIES[ref] ?? whole;
  });
}

function local(name: string): string {
  const i = name.indexOf(":");
  return i < 0 ? name : name.slice(i + 1);
}

const ATTR = /([^\s=/>]+)\s*=\s*("([^"]*)"|'([^']*)')/g;

/** Parse a whole document; returns its root element. */
export function parseXml(src: string): XmlNode {
  // XML's end-of-line handling: a literal CR or CRLF reads as LF (&#13; stays a CR).
  src = src.replace(/\r\n?/g, "\n");
  const root: XmlNode = { name: "#document", attrs: {}, children: [], text: "" };
  const stack: XmlNode[] = [root];
  let i = 0;
  const n = src.length;
  while (i < n) {
    const lt = src.indexOf("<", i);
    const end = lt < 0 ? n : lt;
    if (end > i) stack[stack.length - 1].text += decode(src.slice(i, end));
    if (lt < 0) break;
    if (src.startsWith("<?", lt)) {
      i = skipTo(src, "?>", lt);
    } else if (src.startsWith("<!--", lt)) {
      i = skipTo(src, "-->", lt);
    } else if (src.startsWith("<![CDATA[", lt)) {
      const close = src.indexOf("]]>", lt);
      if (close < 0) throw new XmlError("Unclosed CDATA section");
      stack[stack.length - 1].text += src.slice(lt + 9, close);
      i = close + 3;
    } else if (src.startsWith("<!", lt)) {
      throw new XmlError("Document type declarations are not allowed");
    } else if (src[lt + 1] === "/") {
      const gt = src.indexOf(">", lt);
      if (gt < 0) throw new XmlError("Unclosed end tag");
      const name = local(src.slice(lt + 2, gt).trim());
      const top = stack.pop();
      if (!top || top === root || top.name !== name) throw new XmlError(`Mismatched </${name}>`);
      i = gt + 1;
    } else {
      const gt = tagEnd(src, lt);
      const selfClosing = src[gt - 1] === "/";
      const inner = src.slice(lt + 1, selfClosing ? gt - 1 : gt);
      const space = inner.search(/[\s]/);
      const name = local(space < 0 ? inner : inner.slice(0, space));
      const node: XmlNode = { name, attrs: {}, children: [], text: "" };
      if (space >= 0) {
        for (const m of inner.slice(space).matchAll(ATTR)) node.attrs[local(m[1])] = decode((m[3] ?? m[4] ?? "").replace(/[\t\n]/g, " "));
      }
      stack[stack.length - 1].children.push(node);
      if (!selfClosing) stack.push(node);
      i = gt + 1;
    }
  }
  if (stack.length !== 1) throw new XmlError(`Unclosed <${stack[stack.length - 1].name}>`);
  const top = root.children[0];
  if (!top) throw new XmlError("Empty document");
  return top;
}

function skipTo(src: string, marker: string, from: number): number {
  const at = src.indexOf(marker, from);
  if (at < 0) throw new XmlError(`Missing ${marker}`);
  return at + marker.length;
}

/** The ">" closing a start tag at ``lt``, skipping any inside quoted attribute values. */
function tagEnd(src: string, lt: number): number {
  let quote = "";
  for (let i = lt + 1; i < src.length; i++) {
    const c = src[i];
    if (quote) {
      if (c === quote) quote = "";
    } else if (c === '"' || c === "'") {
      quote = c;
    } else if (c === ">") {
      return i;
    }
  }
  throw new XmlError("Unclosed start tag");
}

// --- Helpers for walking the tree ---------------------------------------------------------

export function child(node: XmlNode | undefined, name: string): XmlNode | undefined {
  return node?.children.find((c) => c.name === name);
}

export function children(node: XmlNode | undefined, name: string): XmlNode[] {
  return node ? node.children.filter((c) => c.name === name) : [];
}

/** Every descendant named ``name``, in document order. */
export function descendants(node: XmlNode, name: string, out: XmlNode[] = []): XmlNode[] {
  for (const c of node.children) {
    if (c.name === name) out.push(c);
    descendants(c, name, out);
  }
  return out;
}
