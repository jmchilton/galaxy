import type { components } from "@/api/schema";

import type { ParsedFetchWorkbookColumnType } from "./types";

type ChecksumColumnType = Extract<ParsedFetchWorkbookColumnType, `hash_${string}`>;
type HashFunction = components["schemas"]["FetchDatasetHash"]["hash_function"];

/** The API's name for the hash function of each type of checksum column. */
export const HASH_FUNCTIONS: Record<ChecksumColumnType, HashFunction> = {
    hash_md5: "MD5",
    hash_sha1: "SHA-1",
    hash_sha256: "SHA-256",
    hash_sha512: "SHA-512",
};

export function isChecksumColumnType(type: ParsedFetchWorkbookColumnType): type is ChecksumColumnType {
    return type in HASH_FUNCTIONS;
}
