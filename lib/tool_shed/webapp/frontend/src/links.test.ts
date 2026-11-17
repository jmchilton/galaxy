import { describe, expect, it } from "vitest"
import { webUrl } from "./links"

describe("webUrl", () => {
    it.each(["https://example.org/tool", "http://example.org", "HTTPS://example.org"])("keeps %s", (url) => {
        expect(webUrl(url)).toBe(url)
    })

    it.each([
        "javascript:void(0)",
        " JavaScript:void(0)",
        "java\tscript:void(0)",
        "data:text/plain,hi",
        "ftp://example.org",
        "/relative/path",
        "",
        null,
        undefined,
    ])("drops %s", (url) => {
        expect(webUrl(url)).toBeNull()
    })
})
