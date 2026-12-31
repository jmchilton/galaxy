<script setup lang="ts">
import { BCardGroup, BCardImg } from "bootstrap-vue";

import type { ExportPlugin } from "@/components/Workflow/Invocation/Export/Plugins";
import { useMarkdown } from "@/composables/markdown";

import SelectableCard from "@/components/Common/SelectableCard.vue";
import ExternalLink from "@/components/ExternalLink.vue";

const { renderMarkdown } = useMarkdown({ openLinksInNewPage: true });

interface Props {
    plugins: ExportPlugin[];
    modelValue: string;
}

const props = defineProps<Props>();

const emit = defineEmits<{
    (e: "update:model-value", value: string): void;
}>();

function selectPlugin(plugin: ExportPlugin) {
    emit("update:model-value", plugin.exportParams.modelStoreFormat);
}

function isSelected(plugin: ExportPlugin): boolean {
    return props.modelValue === plugin.exportParams.modelStoreFormat;
}
</script>

<template>
    <BCardGroup deck>
        <SelectableCard
            v-for="plugin in plugins"
            :key="plugin.id"
            :data-export-format="plugin.exportParams.modelStoreFormat"
            class="export-format-card"
            :selected="isSelected(plugin)"
            :title="plugin.title"
            @select="selectPlugin(plugin)">
            <div v-if="plugin.img">
                <BCardImg :src="plugin.img" :alt="plugin.title" class="export-format-img" />
                <br />
                <ExternalLink v-if="plugin.url" :href="plugin.url">
                    <b>Learn more</b>
                </ExternalLink>
            </div>
            <div v-else v-sanitize-html:links="renderMarkdown(plugin.markdownDescription)" />
        </SelectableCard>
    </BCardGroup>
</template>

<style scoped lang="scss">
.export-format-card {
    transition: border-color 0.15s ease-in-out;

    &:hover {
        border-color: var(--bs-primary);
    }
}

.export-format-img {
    height: auto;
    width: auto;
    max-height: 100px;
    max-width: 100%;
    max-inline-size: -webkit-fill-available;
}
</style>
