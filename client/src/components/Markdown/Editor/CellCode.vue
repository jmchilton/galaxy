<template>
    <div class="cell-code w-100" @focusin="showKeys" @focusout="keysHint = ''">
        <div ref="editor" class="w-100" data-description="markdown cell code" />
        <!-- Ace's label on the code gives screen readers these keys. -->
        <small class="cell-code-keys" aria-hidden="true" data-description="markdown cell code keys">
            {{ keysHint }}
        </small>
    </div>
</template>

<script setup>
import ace from "ace-builds";
// Static imports for ace modes and themes - Vite requires static analysis for ?url imports
import modeJsonUrl from "ace-builds/src-noconflict/mode-json?url";
import modeMarkdownUrl from "ace-builds/src-noconflict/mode-markdown?url";
import modePythonUrl from "ace-builds/src-noconflict/mode-python?url";
import themeGithubLightUrl from "ace-builds/src-noconflict/theme-github_light_default?url";
import { debounce } from "lodash";
import { onBeforeUnmount, onMounted, ref, watch } from "vue";

import localize from "@/utils/localization";

const modeUrls = {
    json: modeJsonUrl,
    markdown: modeMarkdownUrl,
    python: modePythonUrl,
};

const themeUrls = {
    github_light_default: themeGithubLightUrl,
};

const DELAY = 300;

const props = defineProps({
    theme: {
        type: String,
        default: "github_light_default",
    },
    maxLines: {
        type: Number,
        default: 99999,
    },
    mode: {
        type: String,
        default: "json",
    },
    value: {
        type: String,
        required: true,
    },
});

const emit = defineEmits(["change"]);

const editor = ref(null);
const keysHint = ref("");

let aceEditor = null;

const emitChange = debounce((newValue) => {
    emit("change", newValue);
}, DELAY);

/** The line numbers are a Tab stop of their own, where neither of these keys applies. */
function showKeys({ target }) {
    if (target.matches(".ace_text-input")) {
        keysHint.value = localize("Press Esc, then Tab to leave");
    } else if (target.matches(".ace_scroller")) {
        keysHint.value = localize("Press Enter to edit");
    }
}

function buildEditor() {
    const modePath = `ace/mode/${props.mode}`;
    const themePath = `ace/theme/${props.theme}`;
    const modeUrl = modeUrls[props.mode];
    const themeUrl = themeUrls[props.theme];
    ace.config.setModuleUrl(modePath, modeUrl);
    ace.config.setModuleUrl(themePath, themeUrl);
    aceEditor = ace.edit(editor.value, {
        // Without it, Tab only ever indents, so keyboard users can't leave the cell.
        enableKeyboardAccessibility: true,
        highlightActiveLine: false,
        highlightGutterLine: false,
        maxLines: props.maxLines,
        minLines: 1,
        mode: modePath,
        showPrintMargin: false,
        theme: themePath,
        useWorker: false,
        value: props.value,
        wrap: true,
    });

    aceEditor.on("blur", () => {
        aceEditor.setOption("highlightActiveLine", false);
        aceEditor.setOption("highlightGutterLine", false);
        editor.value.classList.remove("cell-code-focus");
    });

    aceEditor.on("change", () => {
        const newValue = aceEditor.getValue();
        emitChange(newValue);
    });

    aceEditor.on("focus", () => {
        aceEditor.setOption("highlightActiveLine", true);
        aceEditor.setOption("highlightGutterLine", true);
        editor.value.classList.add("cell-code-focus");
    });
}

onBeforeUnmount(() => {
    emitChange.cancel();
});

onMounted(() => {
    buildEditor();
});

watch(
    () => props.value,
    (newValue) => {
        if (aceEditor && newValue !== aceEditor.getValue()) {
            aceEditor.setValue(newValue, -1);
        }
    },
);
</script>

<style lang="scss">
@import "@/style/scss/theme/blue.scss";
.cell-code-focus {
    background-color: $gray-100;
}

// Always takes up its line, so the cells below don't move when the focus does.
.cell-code-keys {
    display: block;
    min-height: 1.5em;
    color: $gray-700;
}

// Ace's own ring is too pale to stand out on white.
.cell-code .ace_keyboard-focus:focus {
    box-shadow: inset 0 0 0 2px $brand-primary;
}
</style>
