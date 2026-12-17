export interface SSEFrame {
  event: string;
  id: string | null;
  data: string;
}

function nextLine(buffer: string, endOfStream: boolean) {
  const index = buffer.search(/[\r\n]/);
  if (index < 0) return null;
  if (buffer[index] === "\r" && index === buffer.length - 1 && !endOfStream)
    return null;
  const width = buffer[index] === "\r" && buffer[index + 1] === "\n" ? 2 : 1;
  return { line: buffer.slice(0, index), rest: buffer.slice(index + width) };
}

/** Parse one UTF-8 SSE response while preserving per-frame IDs. */
export async function* parseSSEStream(
  stream: ReadableStream<Uint8Array>,
): AsyncGenerator<SSEFrame> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let eventName = "";
  let eventId: string | null = null;
  let dataLines: string[] = [];
  let reachedEnd = false;

  const consumeLine = (line: string): SSEFrame | null => {
    if (line === "") {
      const frame = dataLines.length
        ? {
            event: eventName || "message",
            id: eventId,
            data: dataLines.join("\n"),
          }
        : null;
      eventName = "";
      eventId = null;
      dataLines = [];
      return frame;
    }
    if (line.startsWith(":")) return null;
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    const rawValue = colon < 0 ? "" : line.slice(colon + 1);
    const value = rawValue.startsWith(" ") ? rawValue.slice(1) : rawValue;
    if (field === "event") eventName = value;
    else if (field === "id" && !value.includes("\0")) eventId = value;
    else if (field === "data") dataLines.push(value);
    return null;
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += done
        ? decoder.decode()
        : decoder.decode(value, { stream: true });
      while (true) {
        const extracted = nextLine(buffer, done);
        if (!extracted) break;
        buffer = extracted.rest;
        const frame = consumeLine(extracted.line);
        if (frame) yield frame;
      }
      if (done) break;
    }
    if (buffer.length > 0) {
      const frame = consumeLine(buffer);
      if (frame) yield frame;
    }
    reachedEnd = true;
    const finalFrame = consumeLine("");
    if (finalFrame) yield finalFrame;
  } finally {
    if (!reachedEnd) {
      try {
        await reader.cancel();
      } catch {
        // Preserve the parser result if cancellation follows a stream error.
      }
    }
    reader.releaseLock();
  }
}
