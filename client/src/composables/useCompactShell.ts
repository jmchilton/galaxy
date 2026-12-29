import { onScopeDispose, watch } from "vue";
import { useRoute } from "vue-router";

import { useCompactViewport } from "@/composables/useCompactViewport";
import { useActivityStore } from "@/stores/activityStore";
import { eventBus } from "@/utils/eventBus";

/** A panel of a shell that covers its center panel on a compact viewport. */
export interface CompactPanel {
    /**
     * What the panel shows: `null`, `undefined` or `false` while it is closed. Showing something
     * else counts as opening it again.
     */
    shows: () => unknown;
    close: () => void;
    /**
     * Whether the panel stays open when the center panel is uncovered to show something new; a
     * navigation passes the path it leaves.
     */
    keep?: (fromPath?: string) => boolean;
}

function isOpen(shows: unknown) {
    return shows !== null && shows !== undefined && shows !== false;
}

/**
 * Behaviour of a shell with an activity bar on a compact viewport, where its panels cover the
 * center panel instead of sitting next to it: one panel at a time, so opening one closes the
 * others; panels start out closed, and close again when the center panel shows something new. Put
 * the `compact-shell` class on the shell while `isCompact`.
 *
 * The side panel of the activity bar is one of the panels. It keeps its compact state out of local
 * storage by itself (see `usePanelState`), so nothing here changes the layout of a wider window.
 *
 * @param panels the panels of the shell other than the activity bar's
 * @param activityBarId the activity bar of the shell
 */
export function useCompactShell(panels: CompactPanel[] = [], activityBarId = "default") {
    const { isCompact } = useCompactViewport();
    const activityStore = useActivityStore(activityBarId);
    const route = useRoute();

    const sideBar: CompactPanel = {
        shows: () => (activityStore.isSideBarOpen ? activityStore.toggledSideBar : null),
        close: () => activityStore.closeSideBar(),
    };
    const allPanels = [sideBar, ...panels];

    function closePanels(shouldClose: (panel: CompactPanel) => boolean) {
        for (const panel of allPanels) {
            if (isOpen(panel.shows()) && shouldClose(panel)) {
                panel.close();
            }
        }
    }

    // An activity can open its side panel and push its route in one go. If that is the route
    // already showing, the push is not a reason to close the panel again.
    const justOpened = new Set<CompactPanel>();

    for (const panel of allPanels) {
        watch(
            panel.shows,
            (shows) => {
                if (!isOpen(shows)) {
                    return;
                }
                justOpened.add(panel);
                Promise.resolve().then(() => justOpened.delete(panel));
                if (isCompact.value) {
                    closePanels((other) => other !== panel);
                }
            },
            { flush: "sync" },
        );
    }

    /**
     * Closes the panels on a compact viewport, for the center panel to show something new.
     *
     * @param fromPath the path a navigation leaves
     */
    function uncoverCenter(fromPath?: string) {
        if (isCompact.value) {
            closePanels((panel) => !panel.keep?.(fromPath));
        }
    }

    watch(isCompact, () => uncoverCenter(), { immediate: true });

    watch(
        () => route.fullPath,
        (_newPath, oldPath) => uncoverCenter(oldPath),
    );

    // Pushing the route that is already showing changes no route, and still asks for the center
    // panel: a history item opened again, for example.
    function onRouterPush() {
        if (isCompact.value) {
            closePanels((panel) => !justOpened.has(panel) && !panel.keep?.(route.fullPath));
        }
    }
    eventBus.on("router-push", onRouterPush);
    onScopeDispose(() => eventBus.off("router-push", onRouterPush));

    return { isCompact, activityStore, uncoverCenter };
}
