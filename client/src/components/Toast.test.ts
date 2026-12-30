import { mount } from "@vue/test-utils";
import BootstrapVue from "bootstrap-vue";
import flushPromises from "flush-promises";
import { expect, it, vi } from "vitest";
import Vue from "vue";
import VueRouter from "vue-router";

import Toast from "./Toast";

// Installed globally, like in the app: bootstrap-vue doesn't make its toasts from a local Vue
Vue.use(BootstrapVue);
Vue.use(VueRouter);

it("links to a page in Galaxy through the router, with the URL prefix", async () => {
    const router = new VueRouter({ mode: "abstract", base: "/prefix", routes: [{ path: "*" }] });
    const wrapper = mount(Toast as object, { router, attachTo: document.body });

    (wrapper.vm as unknown as typeof Toast.methods).showToast("Click here", "Ready", "success", "/pages/editor?id=1");

    const link = await vi.waitFor(() => {
        const found = document.querySelector<HTMLAnchorElement>("a.toast-body");
        expect(found).not.toBeNull();
        return found!;
    });
    expect(link.getAttribute("href")).toBe("/prefix/pages/editor?id=1");

    link.click();
    await flushPromises();
    expect(router.currentRoute.fullPath).toBe("/pages/editor?id=1");
});
