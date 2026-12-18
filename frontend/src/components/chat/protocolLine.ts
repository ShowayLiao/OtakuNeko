/** Only classify candidates. The parsers handle fences before consuming a line. */
const prefix = ":::otaku-ui-v";
export const protocolLine = /^:::otaku-ui-v\d+ /;

export function isProtocolFragment(line: string): boolean {
  return !!line && (prefix.startsWith(line) || /^:::otaku-ui-v\d+$/.test(line));
}

export function hasProtocolLine(content: string, streaming: boolean): boolean {
  if (content.includes(prefix)) return true;
  if (!streaming) return false;
  return isProtocolFragment(content.slice(content.lastIndexOf("\n") + 1).replace(/\r$/, ""));
}
