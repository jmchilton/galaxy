import type { PageContext } from "@/stores/pageEditorStore";

/** Where a page attached to a history opens in the editor. */
export function pageEditUrl({ historyId, invocationId }: PageContext, pageId: string) {
    const query = invocationId ? `?invocation_id=${invocationId}` : "";
    return `/histories/${historyId}/pages/${pageId}${query}`;
}
