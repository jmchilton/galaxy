import type Vue from "vue";
import type { Ref } from "vue";
import { ref } from "vue";

import type ToastComponentFile from "@/components/Toast";

export type ToastComponent = Vue & typeof ToastComponentFile.methods;

let toastRef: Ref<ToastComponent | null> = ref(null);

export const setToastComponentRef = (newRef: typeof toastRef) => {
    // eslint-disable-next-line vue/no-ref-as-operand
    toastRef = newRef;
};

/**
 * Direct export to simplify usage in Options Api component.
 * Use 'useToast' for the Composition Api instead.
 *
 * With `to`, a path inside Galaxy, clicking the toast goes there without reloading the app.
 */
export const Toast = {
    success(message: string, title = "Success", to = "") {
        toastRef.value?.showToast(message, title, "success", to);
    },

    info(message: string, title = "Info", to = "") {
        toastRef.value?.showToast(message, title, "info", to);
    },

    warning(message: string, title = "Warning", to = "") {
        toastRef.value?.showToast(message, title, "warning", to);
    },

    error(message: string, title = "Error", to = "") {
        toastRef.value?.showToast(message, title, "danger", to);
    },
};

export function useToast() {
    return { ...Toast };
}
