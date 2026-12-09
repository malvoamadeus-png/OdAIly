const DAY_MS = 24 * 60 * 60 * 1000;
const MAX_FEED_ITEMS = 20;
const CACHE_VERSION = 2;

export function initialState() {
  return { cursor: null, items: [], tab: "all", filter: "all", cacheVersion: CACHE_VERSION };
}

export function migrateState(state, now = Date.now()) {
  if (state.cacheVersion === CACHE_VERSION) return state;
  const ordered = [...state.items].sort((a, b) => {
    const sequenceA = BigInt(a.sequence || 0);
    const sequenceB = BigInt(b.sequence || 0);
    return sequenceA === sequenceB ? 0 : sequenceA > sequenceB ? -1 : 1;
  });
  const latest = new Set(ordered.filter(item => !item.saved && Date.parse(item.occurredAt) >= now - DAY_MS)
    .slice(0, MAX_FEED_ITEMS).map(item => item.id));
  const items = ordered.filter(item => item.saved || latest.has(item.id))
    .sort((a, b) => Date.parse(b.occurredAt) - Date.parse(a.occurredAt));
  return { ...state, items, cacheVersion: CACHE_VERSION };
}

export function mergePage(state, page, now = Date.now()) {
  if (state.cursor !== null && BigInt(page.cursor) <= BigInt(state.cursor)) {
    const retained = state.items.filter(item => item.saved || Date.parse(item.occurredAt) >= now - DAY_MS);
    return retained.length === state.items.length ? state : { ...state, items: retained };
  }
  const items = new Map(state.items.map(item => [item.id, item]));
  for (const event of page.items) {
    if (state.cursor !== null && BigInt(event.sequence) <= BigInt(state.cursor)) continue;
    const previous = items.get(event.id);
    if (event.deleted) {
      items.delete(event.id);
      continue;
    }
    if (previous && (previous.sequence === event.sequence ||
      (event.kind === "lead" && previous.revision >= event.revision))) continue;
    items.set(event.id, { ...event, unread: true, saved: previous?.saved || false });
  }
  const sorted = [...items.values()].sort((a, b) => Date.parse(b.occurredAt) - Date.parse(a.occurredAt));
  const latest = new Set(sorted.filter(item => !item.saved && Date.parse(item.occurredAt) >= now - DAY_MS)
    .slice(0, MAX_FEED_ITEMS).map(item => item.id));
  return { ...state, cursor: page.cursor, cacheVersion: CACHE_VERSION,
    items: sorted.filter(item => item.saved || latest.has(item.id)) };
}

export function visibleItems(state, open, now = Date.now()) {
  return state.items.filter(item => (state.tab === "all" || item.kind === state.tab) &&
    (state.filter === "saved" ? item.saved : Date.parse(item.occurredAt) >= now - DAY_MS &&
      (state.filter !== "unread" || item.unread || open.has(item.id))));
}

export function unreadCounts(state, now = Date.now()) {
  const recent = state.items.filter(item => item.unread && Date.parse(item.occurredAt) >= now - DAY_MS);
  return { all: recent.length, lead: recent.filter(item => item.kind === "lead").length,
    call: recent.filter(item => item.kind === "call").length,
    aggregate: recent.filter(item => item.kind === "aggregate").length };
}
