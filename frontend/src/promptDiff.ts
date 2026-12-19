export type InlineDiffSegment = {
  kind: 'equal' | 'add' | 'del';
  text: string;
};

export type LineDiffRow =
  | {
      kind: 'equal';
      oldLine: number;
      newLine: number;
      text: string;
    }
  | {
      kind: 'add';
      newLine: number;
      text: string;
    }
  | {
      kind: 'del';
      oldLine: number;
      text: string;
    }
  | {
      kind: 'mod';
      oldLine: number;
      newLine: number;
      oldText: string;
      newText: string;
      inline: InlineDiffSegment[];
      oldInline: InlineDiffSegment[];
      newInline: InlineDiffSegment[];
    };

export type PromptDiffSummary = {
  rows: LineDiffRow[];
  addedLines: number;
  deletedLines: number;
  modifiedLines: number;
  addedChars: number;
  deletedChars: number;
};

export type DiffDisplayBlock =
  | { kind: 'row'; row: LineDiffRow; index: number }
  | { kind: 'fold'; id: string; startIndex: number; endIndex: number; count: number };

const MAX_LCS_CELLS = 250_000;
const MAX_INLINE_CELLS = 100_000;
const TOKEN_PATTERN = /[A-Za-z0-9_]+|\s+|[^\s]/gu;

function normalizeText(value: string): string {
  return value.replace(/\r\n?/g, '\n');
}

function splitLines(value: string): string[] {
  const normalized = normalizeText(value);
  return normalized ? normalized.split('\n') : [];
}

function tokenize(value: string): string[] {
  return value.match(TOKEN_PATTERN) ?? [];
}

function lcsOps<T>(before: T[], after: T[], maxCells: number): Array<{ kind: 'equal' | 'del' | 'add'; value: T }> {
  let prefix = 0;
  while (prefix < before.length && prefix < after.length && before[prefix] === after[prefix]) {
    prefix += 1;
  }

  let beforeEnd = before.length;
  let afterEnd = after.length;
  while (beforeEnd > prefix && afterEnd > prefix && before[beforeEnd - 1] === after[afterEnd - 1]) {
    beforeEnd -= 1;
    afterEnd -= 1;
  }

  const ops: Array<{ kind: 'equal' | 'del' | 'add'; value: T }> = [];
  for (let i = 0; i < prefix; i += 1) {
    ops.push({ kind: 'equal', value: before[i] });
  }

  const midBefore = before.slice(prefix, beforeEnd);
  const midAfter = after.slice(prefix, afterEnd);

  if (midBefore.length === 0) {
    for (const value of midAfter) ops.push({ kind: 'add', value });
  } else if (midAfter.length === 0) {
    for (const value of midBefore) ops.push({ kind: 'del', value });
  } else if (midBefore.length * midAfter.length > maxCells) {
    for (const value of midBefore) ops.push({ kind: 'del', value });
    for (const value of midAfter) ops.push({ kind: 'add', value });
  } else {
    const m = midBefore.length;
    const n = midAfter.length;
    const width = n + 1;
    const dp = new Uint32Array((m + 1) * width);

    for (let i = m - 1; i >= 0; i -= 1) {
      const rowOffset = i * width;
      const nextRowOffset = (i + 1) * width;
      for (let j = n - 1; j >= 0; j -= 1) {
        if (midBefore[i] === midAfter[j]) {
          dp[rowOffset + j] = dp[nextRowOffset + j + 1] + 1;
        } else {
          const down = dp[nextRowOffset + j];
          const right = dp[rowOffset + j + 1];
          dp[rowOffset + j] = down >= right ? down : right;
        }
      }
    }

    let i = 0;
    let j = 0;
    while (i < m && j < n) {
      if (midBefore[i] === midAfter[j]) {
        ops.push({ kind: 'equal', value: midBefore[i] });
        i += 1;
        j += 1;
      } else if (dp[(i + 1) * width + j] >= dp[i * width + (j + 1)]) {
        ops.push({ kind: 'del', value: midBefore[i] });
        i += 1;
      } else {
        ops.push({ kind: 'add', value: midAfter[j] });
        j += 1;
      }
    }
    while (i < m) {
      ops.push({ kind: 'del', value: midBefore[i] });
      i += 1;
    }
    while (j < n) {
      ops.push({ kind: 'add', value: midAfter[j] });
      j += 1;
    }
  }

  for (let i = beforeEnd; i < before.length; i += 1) {
    ops.push({ kind: 'equal', value: before[i] });
  }
  return ops;
}

function mergeSegments(segments: InlineDiffSegment[]): InlineDiffSegment[] {
  const merged: InlineDiffSegment[] = [];
  for (const segment of segments) {
    if (!segment.text) continue;
    const prev = merged[merged.length - 1];
    if (prev && prev.kind === segment.kind) {
      prev.text += segment.text;
    } else {
      merged.push({ kind: segment.kind, text: segment.text });
    }
  }
  return merged;
}

export function diffInlineText(before: string, after: string): {
  inline: InlineDiffSegment[];
  oldInline: InlineDiffSegment[];
  newInline: InlineDiffSegment[];
  addedChars: number;
  deletedChars: number;
} {
  const beforeTokens = tokenize(before);
  const afterTokens = tokenize(after);
  const ops = lcsOps(beforeTokens, afterTokens, MAX_INLINE_CELLS);

  const inline: InlineDiffSegment[] = [];
  const oldInline: InlineDiffSegment[] = [];
  const newInline: InlineDiffSegment[] = [];
  let addedChars = 0;
  let deletedChars = 0;

  for (const op of ops) {
    inline.push({ kind: op.kind, text: op.value });
    if (op.kind === 'equal') {
      oldInline.push({ kind: 'equal', text: op.value });
      newInline.push({ kind: 'equal', text: op.value });
    } else if (op.kind === 'del') {
      oldInline.push({ kind: 'del', text: op.value });
      deletedChars += Array.from(op.value).length;
    } else {
      newInline.push({ kind: 'add', text: op.value });
      addedChars += Array.from(op.value).length;
    }
  }

  return {
    inline: mergeSegments(inline),
    oldInline: mergeSegments(oldInline),
    newInline: mergeSegments(newInline),
    addedChars,
    deletedChars,
  };
}

export function computePromptDiff(before: string, after: string): PromptDiffSummary {
  const beforeLines = splitLines(before);
  const afterLines = splitLines(after);
  const rawOps = lcsOps(beforeLines, afterLines, MAX_LCS_CELLS);

  const rows: LineDiffRow[] = [];
  let oldLine = 1;
  let newLine = 1;
  let addedLines = 0;
  let deletedLines = 0;
  let modifiedLines = 0;
  let addedChars = 0;
  let deletedChars = 0;

  let index = 0;
  while (index < rawOps.length) {
    const current = rawOps[index];
    if (current.kind === 'equal') {
      rows.push({ kind: 'equal', oldLine, newLine, text: current.value });
      oldLine += 1;
      newLine += 1;
      index += 1;
      continue;
    }

    const removed: string[] = [];
    const added: string[] = [];
    while (index < rawOps.length && rawOps[index].kind !== 'equal') {
      if (rawOps[index].kind === 'del') {
        removed.push(rawOps[index].value);
      } else {
        added.push(rawOps[index].value);
      }
      index += 1;
    }

    const paired = Math.min(removed.length, added.length);
    for (let k = 0; k < paired; k += 1) {
      const oldText = removed[k];
      const newText = added[k];
      const inlineDiff = diffInlineText(oldText, newText);
      rows.push({
        kind: 'mod',
        oldLine,
        newLine,
        oldText,
        newText,
        inline: inlineDiff.inline,
        oldInline: inlineDiff.oldInline,
        newInline: inlineDiff.newInline,
      });
      oldLine += 1;
      newLine += 1;
      modifiedLines += 1;
      addedChars += inlineDiff.addedChars;
      deletedChars += inlineDiff.deletedChars;
    }

    for (let k = paired; k < removed.length; k += 1) {
      const text = removed[k];
      rows.push({ kind: 'del', oldLine, text });
      oldLine += 1;
      deletedLines += 1;
      deletedChars += Array.from(text).length;
    }

    for (let k = paired; k < added.length; k += 1) {
      const text = added[k];
      rows.push({ kind: 'add', newLine, text });
      newLine += 1;
      addedLines += 1;
      addedChars += Array.from(text).length;
    }
  }

  return { rows, addedLines, deletedLines, modifiedLines, addedChars, deletedChars };
}

export function buildDisplayBlocks(
  rows: LineDiffRow[],
  options: { showAll: boolean; expandedFolds: Set<string>; contextLines?: number },
): DiffDisplayBlock[] {
  const { showAll, expandedFolds, contextLines = 3 } = options;
  if (showAll || rows.length === 0) {
    return rows.map((row, index) => ({ kind: 'row', row, index }));
  }

  const changedIndices: number[] = [];
  for (let i = 0; i < rows.length; i += 1) {
    if (rows[i].kind !== 'equal') {
      changedIndices.push(i);
    }
  }
  if (changedIndices.length === 0) {
    return rows.map((row, index) => ({ kind: 'row', row, index }));
  }

  const visible = new Uint8Array(rows.length);
  for (const idx of changedIndices) {
    const start = Math.max(0, idx - contextLines);
    const end = Math.min(rows.length - 1, idx + contextLines);
    for (let i = start; i <= end; i += 1) {
      visible[i] = 1;
    }
  }

  const blocks: DiffDisplayBlock[] = [];
  let i = 0;
  while (i < rows.length) {
    if (visible[i]) {
      blocks.push({ kind: 'row', row: rows[i], index: i });
      i += 1;
      continue;
    }
    const startIndex = i;
    while (i < rows.length && !visible[i]) {
      i += 1;
    }
    const endIndex = i - 1;
    const count = endIndex - startIndex + 1;
    const foldId = `${startIndex}-${endIndex}`;
    // Avoid folding a single unchanged line because the fold bar takes the same height.
    if (count <= 2 || expandedFolds.has(foldId)) {
      for (let j = startIndex; j <= endIndex; j += 1) {
        blocks.push({ kind: 'row', row: rows[j], index: j });
      }
    } else {
      blocks.push({ kind: 'fold', id: foldId, startIndex, endIndex, count });
    }
  }
  return blocks;
}
