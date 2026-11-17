// Repository links are user-supplied and older rows predate any server-side
// check, so only http(s) URLs are ever bound to an href.
export function webUrl(value: string | null | undefined): string | null {
    if (!value) {
        return null
    }
    try {
        const { protocol } = new URL(value)
        return protocol === "http:" || protocol === "https:" ? value : null
    } catch {
        return null
    }
}
