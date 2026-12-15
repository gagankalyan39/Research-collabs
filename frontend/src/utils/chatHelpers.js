/**
 * Shared pure formatting & state helpers for AssistantView and FloatingChatbot.
 */

export const CHAT_ID_STORAGE_KEY = "crc_active_chat_id";
export const PROVIDER_STORAGE_KEY = "crc_provider_mode";

export function getStoredChatId() {
  try {
    const saved = localStorage.getItem(CHAT_ID_STORAGE_KEY);
    return saved && /^\d+$/.test(saved) ? Number(saved) : null;
  } catch {
    return null;
  }
}

export function setStoredChatId(chatId) {
  try {
    if (chatId) {
      localStorage.setItem(CHAT_ID_STORAGE_KEY, String(chatId));
    } else {
      localStorage.removeItem(CHAT_ID_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota issues
  }
}

export function getStoredProviderMode() {
  try {
    const val = localStorage.getItem(PROVIDER_STORAGE_KEY);
    return val === "gemini" || val === "lm_studio" || val === "auto" ? val : "auto";
  } catch {
    return "auto";
  }
}

export function setStoredProviderMode(mode) {
  try {
    if (mode) localStorage.setItem(PROVIDER_STORAGE_KEY, String(mode));
  } catch {
    // Ignore
  }
}

export function autoGrowTextarea(el, maxHeight = 140) {
  if (!el) return;
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, maxHeight)}px`;
}

export function summarizeSources(sources) {
  if (!Array.isArray(sources) || sources.length === 0) return "";
  const titles = Array.from(new Set(sources.map((s) => s.title).filter(Boolean)));
  const pages = sources
    .flatMap((s) => [Number(s.page_start || 0), Number(s.page_end || 0)])
    .filter((p) => p > 0);
  const minP = pages.length ? Math.min(...pages) : null;
  const maxP = pages.length ? Math.max(...pages) : null;
  const titleLabel =
    titles.length === 1
      ? titles[0].slice(0, 62) + (titles[0].length > 62 ? "..." : "")
      : `${titles.length} research papers`;
  const pageLabel = minP ? (minP === maxP ? `p. ${minP}` : `pp. ${minP}-${maxP}`) : "";
  return pageLabel ? `${titleLabel} · ${pageLabel}` : titleLabel;
}

export function getKeyExcerpts(message) {
  const sources = Array.isArray(message?.sources) ? message.sources : [];
  const citedSet = new Set(
    Array.isArray(message?.verified_citations) ? message.verified_citations : []
  );
  const filtered =
    citedSet.size > 0 ? sources.filter((s) => citedSet.has(s.citation_id)) : sources;
  return {
    sources,
    keyExcerpts: filtered.slice(0, 5),
  };
}
