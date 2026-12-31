<script lang="ts">
import { faLink, faUndo, faUnlink } from "@fortawesome/free-solid-svg-icons";
import { FontAwesomeIcon } from "@fortawesome/vue-fontawesome";
import type { ICellRendererParams } from "ag-grid-community";
import { defineComponent, type PropType } from "vue";

import { usePairingDatasetTargetsStore } from "@/stores/collectionBuilderItemsStore";

import { showHid } from "./useCollectionCreator";

import GButton from "@/components/BaseComponents/GButton.vue";

type StoreType = ReturnType<typeof usePairingDatasetTargetsStore>;

/**
 * A `minWidth` for the column this cell renders in. A pair's row drag handle, two buttons and direction
 * label take about 200px, so this leaves a little over 100px for each dataset name.
 */
export const PAIRED_DATASET_CELL_MIN_WIDTH = 330;

export default defineComponent({
    components: {
        FontAwesomeIcon,
        GButton,
    },
    props: {
        // ag-grid-vue3 mounts cell renderers with their params as this prop
        params: { type: Object as PropType<ICellRendererParams>, required: true },
    },
    data() {
        return {
            showHid: showHid,
            faLink,
            faUndo,
            faUnlink,
        };
    },
    computed: {
        isPaired(): boolean {
            return "forward" in (this.params?.value || {});
        },
        isUnpairedTarget(): boolean {
            const value = this.params?.value || {};
            if ("unpaired" in value) {
                const unpaired = value.unpaired;
                return this.pairingTargetsStore().unpairedTarget == unpaired.id;
            } else {
                return false;
            }
        },
        dragging(): boolean {
            return this.pairingTargetsStore().draggedNodeId == this.params.value.unpaired?.id;
        },
        dropOver() {
            return this.pairingTargetsStore().dropTargetId == this.params.value.unpaired?.id;
        },
        unpairedTitle(): string {
            const unpaired = this.params.value.unpaired;
            return this.showElementExtension ? `${unpaired.name} (${unpaired.extension})` : unpaired.name;
        },
        showElementExtension() {
            const unpaired = this.params?.value.unpaired;
            const showElementExtension = this.pairingTargetsStore().getShowElementExtension();
            if (!unpaired || !showElementExtension) {
                return false;
            }
            return showElementExtension(unpaired);
        },
    },
    methods: {
        pairingTargetsStore(): StoreType {
            const pinia = this.params.context.pinia;
            const pairingTargetsStore = usePairingDatasetTargetsStore(pinia);
            return pairingTargetsStore;
        },
        onSwap() {
            this.params.context.onSwap(this.params.value);
        },
        onUnpairedClick() {
            this.params.context.onUnpairedClick(this.params.value);
        },
        onDragStart() {
            this.pairingTargetsStore().startDrag(this.params.value.unpaired?.id);
        },
        onDragEnd() {
            this.pairingTargetsStore().endDrag();
        },
        onDragEnter() {
            this.pairingTargetsStore().setDropTarget(this.params.value.unpaired?.id);
        },
        onDragLeave() {
            this.pairingTargetsStore().setDropTarget(null);
        },
        onUnpair() {
            this.params.context.onUnpair(this.params.value);
        },
        onDrop() {
            const pairingTargetsStore = this.pairingTargetsStore();
            const draggedNodeId = pairingTargetsStore.draggedNodeId;
            const dropTargetId = this.params.value.unpaired?.id;

            if (draggedNodeId && draggedNodeId !== dropTargetId) {
                this.params.context.onPair(dropTargetId, draggedNodeId, "drag_and_drop");
            }

            pairingTargetsStore.endDrag(); // Clear drag state
        },
    },
});
</script>
<template>
    <div>
        <div v-if="isPaired" class="paired-datasets-cell">
            <GButton
                class="paired-action-button"
                transparent
                icon-only
                inline
                size="small"
                title="Swap forward and reverse"
                @click="onSwap">
                <FontAwesomeIcon size="2x" :icon="faUndo" class="paired-action-icon" />
            </GButton>
            <GButton
                class="paired-action-button"
                transparent
                icon-only
                inline
                size="small"
                title="Unpair"
                @click="onUnpair">
                <FontAwesomeIcon size="2x" :icon="faUnlink" class="paired-action-icon" />
            </GButton>
            <div class="text-container">
                <span class="dataset-line" :title="params.value.forward.name">
                    <span class="direction">FORWARD</span>
                    <span v-if="showHid" class="dataset-hid">{{ params.value.forward.hid }}: </span>
                    <span class="dataset-name" data-description="forward dataset name">{{
                        params.value.forward.name
                    }}</span>
                </span>
                <span class="dataset-line" :title="params.value.reverse.name">
                    <span class="direction">REVERSE</span>
                    <span v-if="showHid" class="dataset-hid">{{ params.value.reverse.hid }}: </span>
                    <span class="dataset-name" data-description="reverse dataset name">{{
                        params.value.reverse.name
                    }}</span>
                </span>
            </div>
        </div>
        <div v-else class="paired-datasets-cell">
            <div
                class="icon-wrapper"
                :class="{ dragging: dragging, 'drop-target': dropOver }"
                :draggable="true"
                @click="onUnpairedClick"
                @dragstart="onDragStart"
                @dragover.prevent
                @dragenter="onDragEnter"
                @dragleave="onDragLeave"
                @dragend="onDragEnd"
                @drop="onDrop">
                <FontAwesomeIcon
                    size="2x"
                    :icon="faLink"
                    class="paired-action-icon"
                    :class="{ dragging: dragging, 'active-target': isUnpairedTarget, 'fa-beat': isUnpairedTarget }" />
            </div>
            <div class="text-container">
                <div><span class="direction">UNPAIRED</span></div>
                <div class="dataset-line" :title="unpairedTitle">
                    <span v-if="showHid" class="dataset-hid">{{ params.value.unpaired.hid }}: </span>
                    <span class="dataset-name">{{ params.value.unpaired.name }}</span>
                    <span v-if="showElementExtension" class="dataset-extension-wrapper">
                        (<span class="dataset-extension">{{ params.value.unpaired.extension }}</span
                        >)
                    </span>
                </div>
            </div>
        </div>
    </div>
</template>

<style lang="scss">
@import "@/style/scss/theme/blue.scss";

.paired-datasets-cell {
    display: flex;
    align-items: center; /* Vertically center icon and text */
    height: 100%; /* Ensure it spans the full cell height */
    padding: 5px; /* Add padding for spacing */
    box-sizing: border-box;
    font-weight: bold;
}

.paired-datasets-cell .paired-action-icon {
    margin-right: 10px;
}

/* The button's padding and border already add 6px around the icon. */
.paired-datasets-cell .paired-action-button {
    flex-shrink: 0;
    margin-right: 4px;

    .paired-action-icon {
        margin-right: 0;
    }
}

.paired-datasets-cell .direction {
    font-weight: normal;
    color: gray;
}

.paired-datasets-cell .dataset-hid {
    font-weight: normal;
}

.paired-datasets-cell .dataset-extension-wrapper {
    font-weight: normal;
    font-style: italic;
}

.paired-datasets-cell .icon-wrapper {
    display: flex; /* Ensure the wrapper uses flex layout */
    align-items: center; /* Center the icon within the wrapper */
    justify-content: center; /* Center horizontally for safety */
    flex-shrink: 0;
    margin: 0; /* Remove any default margins */
    padding: 0; /* Remove any default padding */
}

.paired-datasets-cell .dragging {
    color: $brand-primary;
}

.paired-datasets-cell .active-target {
    color: $brand-primary;
}

.paired-datasets-cell .drop-target {
    color: $brand-success;
}

.paired-datasets-cell .text-container {
    display: flex;
    flex-direction: column; /* Stack lines vertically */
    justify-content: center; /* Center the text vertically within its area */
    line-height: 1.2; /* Adjust spacing between lines */
    min-width: 0; /* Let the lines shrink to the cell instead of running past it */
    white-space: nowrap; /* Prevent wrapping if needed */
}

/* The ellipsis goes on each line: text-overflow has no effect on a flex container's children. */
.paired-datasets-cell .dataset-line {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
}
</style>
