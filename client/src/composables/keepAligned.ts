import { useEventListener, useResizeObserver, useTimeoutFn } from "@vueuse/core";
import { computed, shallowRef } from "vue";

const ALIGN_TIMEOUT = 3000;

/** Children of the closest scrollable ancestor, whose resizing can move the element */
function scrollerChildren(element: HTMLElement) {
    let scroller = element.parentElement;
    while (scroller && !/(auto|scroll)/.test(getComputedStyle(scroller).overflowY)) {
        scroller = scroller.parentElement;
    }
    return Array.from(scroller?.children ?? []) as HTMLElement[];
}

/** Scrolls an element to the top and keeps it there as content around it loads, until user input or a timeout. */
export function useKeepAligned() {
    const target = shallowRef<HTMLElement | null>(null);

    function align() {
        target.value?.scrollIntoView({ block: "start" });
    }

    function stopAligning() {
        target.value = null;
    }

    const { start: startTimeout } = useTimeoutFn(stopAligning, ALIGN_TIMEOUT, { immediate: false });

    function startAligning(element: HTMLElement) {
        target.value = element;
        align();
        startTimeout();
    }

    useResizeObserver(
        computed(() => (target.value ? scrollerChildren(target.value) : [])),
        align,
    );
    // Focus may be outside the scroller, so listen for input anywhere.
    useEventListener(
        () => (target.value ? window : null),
        ["wheel", "touchstart", "keydown", "mousedown"],
        stopAligning,
        { capture: true, passive: true },
    );

    return { startAligning, stopAligning };
}
