// utilities for populating the rule builder from parsed "fetch workbook"s.
import { MAPPING_TARGETS } from "@/components/RuleBuilder/rule-definitions";

import type {
    ColumnMappingType,
    ParsedFetchWorkbook,
    ParsedFetchWorkbookColumn,
    ParsedSampleSheetWorkbook,
    RawRowData,
    RuleBuilderMapping,
    RulesCreatingWhat,
} from "./types";

export function hasData(parsedWorkbook: ParsedFetchWorkbook): boolean {
    return parsedWorkbook.rows.length > 0;
}

export interface ForBuilderResponse {
    initialElements: string[][];
    rulesCreatingWhat: RulesCreatingWhat;
    initialMapping: RuleBuilderMapping;
    ignoredColumnTitles: string[];
}

/** The headers of the columns that Galaxy doesn't use, in the order of the workbook. */
export function getIgnoredColumnTitles(
    parseLog: ParsedFetchWorkbook["parse_log"] | ParsedSampleSheetWorkbook["parse_log"],
): string[] {
    return parseLog.flatMap((entry) => ("ignored_column_title" in entry ? [entry.ignored_column_title] : []));
}

export function forBuilder(parsedWorkbook: ParsedFetchWorkbook): ForBuilderResponse {
    const initialElements: RawRowData = [];
    const rulesCreatingWhat = creatingWhat(parsedWorkbook);
    for (const row of parsedWorkbook.rows) {
        const rowAsString: string[] = [];
        for (const column of parsedWorkbook.columns) {
            const rowKey: string = columnToRowKey(column);
            const cellValue = row[rowKey];
            if (cellValue === undefined) {
                throw Error("Error processing server response.");
            }
            rowAsString.push(cellValue || "");
        }
        initialElements.push(rowAsString);
    }
    const initialMapping = buildInitialMapping(parsedWorkbook);
    return {
        initialElements,
        initialMapping,
        rulesCreatingWhat,
        ignoredColumnTitles: getIgnoredColumnTitles(parsedWorkbook.parse_log),
    };
}

function columnToRowKey(column: ParsedFetchWorkbookColumn): string {
    if (column.type_index == 0) {
        return column.type;
    } else {
        return `${column.type}_${column.type_index}`;
    }
}

function creatingWhat(parsedWorkbook: ParsedFetchWorkbook): RulesCreatingWhat {
    if (parsedWorkbook.workbook_type == "datasets") {
        return "datasets";
    } else {
        return "collections";
    }
}

function buildInitialMapping(parsedWorkbook: ParsedFetchWorkbook): RuleBuilderMapping {
    const columnMappings: RuleBuilderMapping = [];
    for (let index = 0; index < parsedWorkbook.columns.length; index++) {
        const column = parsedWorkbook.columns[index] as ParsedFetchWorkbookColumn;
        const type: ColumnMappingType = column.type;
        if (column.type_index > 0) {
            for (const columnMapping of columnMappings) {
                if (columnMapping.type == type) {
                    columnMapping.columns.push(index);
                }
            }
        } else {
            columnMappings.push({
                type: type,
                columns: [index],
            });
        }
    }
    return columnMappings;
}

// What follows is a copy of lib/galaxy/model/dataset_collections/rule_target_columns.py, which explains the rule.
// Change both, and add cases to rule_target_column_specification.yml, which tests both.

function columnTitleWords(columnTitle: string): string[] {
    const spacedTitle = columnTitle
        .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
        .toLowerCase()
        .replaceAll("(s)", "");
    const words = spacedTitle.match(/[a-z]+|[0-9]+|(?:(?![a-z0-9])[\p{L}\p{N}])+/gu) ?? [];
    return words.map((word) => word.replace(/(.)s$/, "$1"));
}

type ColumnTitles = { column_titles?: string[]; column_title_terms?: string[] };

const TARGETS = Object.entries<ColumnTitles>(MAPPING_TARGETS);

function targetTypesBy(key: keyof ColumnTitles): Map<string, ColumnMappingType> {
    return new Map(
        TARGETS.flatMap(([type, target]) =>
            (target[key] ?? []).map((title) => [columnTitleWords(title).join(""), type]),
        ),
    );
}

const TARGET_TYPES_BY_TITLE = targetTypesBy("column_titles");
const TARGET_TYPES_BY_TERM = targetTypesBy("column_title_terms");
const TERMS = TARGETS.flatMap(([_type, target]) => target.column_title_terms ?? []);
const MAX_TERM_WORDS = Math.max(...TERMS.map((term) => columnTitleWords(term).length));

function withAndWithoutLastNumber(words: string[]): string[][] {
    return /^[0-9]/.test(words.at(-1) ?? "") ? [words, words.slice(0, -1)] : [words];
}

function firstTargetType(
    candidates: string[][],
    targetTypes: Map<string, ColumnMappingType>,
): ColumnMappingType | undefined {
    return candidates.map((words) => targetTypes.get(words.join(""))).find((type) => type !== undefined);
}

export function columnTitleToTargetType(columnTitle: string): ColumnMappingType | undefined {
    const words = columnTitleWords(columnTitle).filter((word) => word !== "optional");
    const titles = withAndWithoutLastNumber(words);
    const wordsForTerms = words.filter((word) => word !== "forward" && word !== "reverse");
    const lengths = Array.from({ length: MAX_TERM_WORDS }, (_, index) => MAX_TERM_WORDS - index);
    const endings = withAndWithoutLastNumber(wordsForTerms).flatMap((title) =>
        lengths.map((length) => title.slice(-length)),
    );
    const beginnings = lengths.map((length) => wordsForTerms.slice(0, length));
    const terms = [...endings, ...beginnings];
    return firstTargetType(titles, TARGET_TYPES_BY_TITLE) ?? firstTargetType(terms, TARGET_TYPES_BY_TERM);
}
