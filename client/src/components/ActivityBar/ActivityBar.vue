<script setup lang="ts">
import type { IconDefinition } from "@fortawesome/fontawesome-svg-core";
import { faBell, faEllipsisH, faUserCog } from "@fortawesome/free-solid-svg-icons";
import { watchImmediate } from "@vueuse/core";
import { BNav } from "bootstrap-vue";
import { storeToRefs } from "pinia";
import { computed, type Ref, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import draggable from "vuedraggable";

import { useConfig } from "@/composables/config";
import { useActiveContext } from "@/composables/useActiveContext";
import { convertDropData, isActivityAvailable } from "@/stores/activitySetup";
import { useActivityStore } from "@/stores/activityStore";
import type { Activity } from "@/stores/activityStoreTypes";
import { useChatStore } from "@/stores/chatStore";
import { useEventStore } from "@/stores/eventStore";
import { useUnprivilegedToolStore } from "@/stores/unprivilegedToolStore";
import { useUserStore } from "@/stores/userStore";
import localize from "@/utils/localization";

import ChatHistoryPanel from "../GalaxyAI/ChatHistoryPanel.vue";
import InvocationsPanel from "../Panels/InvocationsPanel.vue";
import ActivityBarHeader from "./ActivityBarHeader.vue";
import ActivityBarSeparator from "./ActivityBarSeparator.vue";
import ActivityItem from "./ActivityItem.vue";
import InteractiveItem from "./Items/InteractiveItem.vue";
import NotificationItem from "./Items/NotificationItem.vue";
import UploadItem from "./Items/UploadItem.vue";
import AdminPanel from "@/components/admin/AdminPanel.vue";
import FlexPanel from "@/components/Panels/FlexPanel.vue";
import HistoryGraphPanel from "@/components/Panels/HistoryGraphPanel.vue";
import InteractiveToolsPanel from "@/components/Panels/InteractiveToolsPanel.vue";
import MultiviewPanel from "@/components/Panels/MultiviewPanel.vue";
import NotificationsPanel from "@/components/Panels/NotificationsPanel.vue";
import SettingsPanel from "@/components/Panels/SettingsPanel.vue";
import ToolPanel from "@/components/Panels/ToolPanel.vue";
import UploadPanel from "@/components/Panels/Upload/UploadPanel.vue";
import UserToolPanel from "@/components/Panels/UserToolPanel.vue";
import VisualizationPanel from "@/components/Visualizations/VisualizationPanel.vue";

const props = withDefaults(
    defineProps<{
        defaultActivities?: Activity[];
        activityBarId?: string;
        specialActivities?: Activity[];
        exitActivity?: Activity;
        runActivity?: Activity;
        showAdmin?: boolean;
        optionsTitle?: string;
        optionsTooltip?: string;
        optionsHeading?: string;
        optionsIcon?: IconDefinition;
        optionsSearchPlaceholder?: string;
        initialActivity?: string;
        hidePanel?: boolean;
        headerIcon?: IconDefinition;
        headerTitle?: string;
        /**
         * The layout of a compact shell: a bottom bar that scrolls sideways or, on a short viewport
         * (a phone held on its side), a rail that scrolls up and down; the side panel covers the shell.
         */
        compact?: boolean;
    }>(),
    {
        defaultActivities: undefined,
        activityBarId: "default",
        specialActivities: () => [],
        exitActivity: undefined,
        runActivity: undefined,
        showAdmin: true,
        optionsTitle: "More",
        optionsHeading: "Additional Activities",
        optionsIcon: () => faEllipsisH,
        optionsSearchPlaceholder: "Search Activities",
        optionsTooltip: "View additional activities",
        initialActivity: undefined,
        hidePanel: false,
        headerIcon: undefined,
        headerTitle: undefined,
        compact: false,
    },
);

// require user to long click before dragging
const DRAG_DELAY = 50;

const { config, isConfigLoaded } = useConfig();

const route = useRoute();
const router = useRouter();
const userStore = useUserStore();
const chatStore = useChatStore();
const { activeContext } = useActiveContext();

// Notebook context must never use center mode — the chat panel floats alongside
// the page editor, so force right-panel whenever we enter a notebook context.
watch(activeContext, (ctx) => {
    if (ctx?.contextType === "notebook" && chatStore.isCenterMode) {
        chatStore.setLocation("right");
    }
});

const eventStore = useEventStore();
const activityStore = useActivityStore(props.activityBarId);

const unprivilegedToolStore = useUnprivilegedToolStore();
const { canUseUnprivilegedTools } = storeToRefs(unprivilegedToolStore);

if (props.initialActivity) {
    activityStore.toggledSideBar = props.initialActivity;
}

watchImmediate(
    () => props.defaultActivities,
    (defaults) => {
        if (defaults) {
            activityStore.overrideDefaultActivities(defaults);
        } else {
            activityStore.resetDefaultActivities();
        }
    },
);

watchImmediate(
    () => props.specialActivities,
    (specials) => {
        activityStore.setSpecialPanelActivityIds(specials.filter((a) => a.panel).map((a) => a.id));
    },
);

const { isAdmin, isAnonymous } = storeToRefs(userStore);

const emit = defineEmits<{
    (e: "dragstart", dragItem: Activity | null): void;
    (e: "activityClicked", activityId: string): void;
}>();

// activities from store
const { activities: storeActivities, isSideBarOpen, sidePanelWidth } = storeToRefs(activityStore);

/** The gates `isActivityAvailable` judges an activity by */
const availability = computed(() => ({
    canUseUnprivilegedTools: canUseUnprivilegedTools.value,
    config: config.value,
}));

const activities = computed({
    get() {
        return storeActivities.value.filter((activity) => isActivityAvailable(activity.id, availability.value));
    },
    set(newActivities: Activity[]) {
        // Find any filtered-out activities and add them back
        const filteredOut = storeActivities.value.filter(
            (activity) => !isActivityAvailable(activity.id, availability.value),
        );
        storeActivities.value = [...newActivities, ...filteredOut];
    },
});

// drag references
const dragTarget: Ref<EventTarget | null> = ref(null);
const dragItem: Ref<Activity | null> = ref(null);

// drag state
const isDragging = ref(false);

// computed values
const canDrag = computed(() => isActiveSideBar("settings"));

// The compact bar scrolls as a whole, instead of its first list between the header and the other list.
const listClass = computed(() =>
    props.compact ? "nav flex-nowrap" : "nav flex-column flex-nowrap p-1 h-100 vertical-overflow",
);

/**
 * Checks if the route of an activity is currently being visited and panels are collapsed
 */
function isActiveRoute(activityTo?: string | null) {
    return route.path === activityTo && isActiveSideBar("");
}

/**
 * Checks if a panel has been expanded
 */
function isActiveSideBar(menuKey: string) {
    return activityStore.toggledSideBar === menuKey;
}

/**
 * Checks if an activity is shown in the bar to the current user
 */
function isInBar(activity: Activity) {
    return activity.visible && (activity.anonymous || !isAnonymous.value);
}

/**
 * Checks if an activity that has a panel should have the `is-active` prop
 */
function panelActivityIsActive(activity: Activity) {
    if (activity.id === "galaxyai" && !chatStore.isCenterMode && chatStore.chatVisible) {
        return true;
    }
    return isActiveSideBar(activity.id) || isActiveRoute(activity.to);
}

/**
 * Evaluates the drop data and keeps track of the drop area
 */
function onDragEnter(evt: MouseEvent) {
    const eventData = eventStore.getDragData();
    if (eventData && !eventStore.multipleDragData) {
        dragTarget.value = evt.target;
        dragItem.value = convertDropData(eventData);
        emit("dragstart", dragItem.value);
    } else {
        dragItem.value = null;
    }
}

/**
 * Removes the dragged activity when exiting the drop area
 */
function onDragLeave(evt: MouseEvent) {
    if (dragItem.value && dragTarget.value == evt.target) {
        const dragId = dragItem.value.id;
        storeActivities.value = storeActivities.value.filter((a) => a.id !== dragId);
    }
}

/**
 * Insert the dragged item into the activities list
 */
function onDragOver(evt: MouseEvent) {
    const target = (evt.target as HTMLElement).closest(".activity-item");
    if (target && dragItem.value) {
        const targetId = target.id;
        const targetIndex = activities.value.findIndex((a) => `activity-${a.id}` === targetId);
        if (targetIndex !== -1) {
            const dragId: string = dragItem.value.id;
            const targetActivity = activities.value[targetIndex];
            if (targetActivity && targetActivity.id !== dragId) {
                const activitiesTemp = activities.value.filter((a) => a.id !== dragId);
                activitiesTemp.splice(targetIndex, 0, dragItem.value);
                storeActivities.value = activitiesTemp;
            }
        }
    }
}

/**
 * Tracks the state of activities which expand or collapse the sidepanel
 */
function toggleSidebar(toggle: string = "", to: string | null = null) {
    // if an activity's dedicated panel/sideBar is already active
    // but the route is different, don't collapse
    if (toggle && to && !(route.path === to) && isActiveSideBar(toggle)) {
        return;
    }
    activityStore.toggleSideBar(toggle);
}

function onChatGxyClick() {
    // On notebook routes, always use the right panel — never navigate to center.
    if (activeContext.value?.contextType === "notebook") {
        if (chatStore.isCenterMode) {
            chatStore.setLocation("right");
        }
        chatStore.toggleChat();
        if (isActiveSideBar("galaxyai")) {
            toggleSidebar("galaxyai");
        }
        return;
    }

    if (chatStore.isCenterMode) {
        toggleSidebar("galaxyai");
        if (!route.path.startsWith("/galaxyai")) {
            router.push("/galaxyai");
        }
    } else {
        chatStore.toggleChat();

        // if we click the activity, in not center mode, and the sidebar is open, we close it as well
        if (isActiveSideBar("galaxyai")) {
            toggleSidebar("galaxyai");
        }
    }
}

function onActivityClicked(activity: Activity) {
    if (activity.click) {
        emit("activityClicked", activity.id);
    } else {
        toggleSidebar();
    }
}

function setActiveSideBar(key: string) {
    activityStore.toggledSideBar = key;
}

defineExpose({
    isActiveSideBar,
    setActiveSideBar,
});
</script>

<template>
    <div class="activity-bar-container d-flex" :class="{ 'activity-bar-container-compact': props.compact }">
        <!-- while this warning is correct, it is hiding too many other errors -->
        <!-- eslint-disable-next-line vuejs-accessibility/no-static-element-interactions -->
        <div
            class="activity-bar d-flex no-highlight"
            :class="props.compact ? 'activity-popper-disabled' : 'flex-column'"
            data-description="activity bar"
            @dragover.prevent="onDragOver"
            @dragenter.prevent="onDragEnter"
            @dragleave.prevent="onDragLeave">
            <!-- Compact: tapping the active activity closes the side panel, and touch has no hover for tooltips. -->
            <ActivityBarHeader
                v-if="!props.compact"
                :icon="props.headerIcon"
                :title="props.headerTitle"
                :is-side-bar-open="isSideBarOpen"
                @close-sidebar="activityStore.closeSideBar" />
            <draggable
                v-model="activities"
                tag="ul"
                item-key="id"
                :class="[listClass, { 'activity-popper-disabled': isDragging }]"
                :disabled="!canDrag"
                :force-fallback="true"
                chosen-class="activity-chosen-class"
                :delay="DRAG_DELAY"
                drag-class="activity-drag-class"
                ghost-class="activity-chosen-class"
                @start="isDragging = true"
                @end="isDragging = false">
                <template v-slot:item="{ element: activity }">
                    <!-- Sortable needs one element per activity, so an activity that isn't in the bar keeps a hidden one -->
                    <li :class="{ 'activity-can-drag': canDrag }" :hidden="!isInBar(activity)">
                        <template v-if="isInBar(activity)">
                            <UploadItem
                                v-if="activity.id === 'upload'"
                                :id="`${activity.id}`"
                                :key="activity.id"
                                :activity-bar-id="props.activityBarId"
                                :icon="activity.icon"
                                :title="activity.title"
                                :tooltip="activity.tooltip" />
                            <InteractiveItem
                                v-else-if="activity.to && activity.id === 'interactivetools'"
                                :id="`${activity.id}`"
                                :key="activity.id"
                                :activity-bar-id="props.activityBarId"
                                :icon="activity.icon"
                                :is-active="panelActivityIsActive(activity)"
                                :title="activity.title"
                                :tooltip="activity.tooltip"
                                :to="activity.to"
                                @click="toggleSidebar(activity.id, activity.to)" />
                            <ActivityItem
                                v-else-if="activity.id === 'galaxyai'"
                                :id="`${activity.id}`"
                                :key="activity.id"
                                :activity-bar-id="props.activityBarId"
                                :icon="activity.icon"
                                :is-active="panelActivityIsActive(activity)"
                                :title="activity.title"
                                :tooltip="activity.tooltip"
                                @click="onChatGxyClick" />
                            <ActivityItem
                                v-else-if="activity.panel"
                                :id="`${activity.id}`"
                                :key="activity.id"
                                :activity-bar-id="props.activityBarId"
                                :icon="activity.icon"
                                :indicator="activity.indicator"
                                :indicator-variant="activity.indicatorVariant"
                                :is-active="panelActivityIsActive(activity)"
                                :title="activity.title"
                                :tooltip="activity.tooltip"
                                :to="activity.to || ''"
                                @click="toggleSidebar(activity.id, activity.to)" />
                            <ActivityItem
                                v-else
                                :id="`${activity.id}`"
                                :key="activity.id"
                                :indicator="activity.indicator"
                                :indicator-variant="activity.indicatorVariant"
                                :activity-bar-id="props.activityBarId"
                                :icon="activity.icon"
                                :is-active="isActiveRoute(activity.to)"
                                :title="activity.title"
                                :tooltip="activity.tooltip"
                                :to="activity.to ?? undefined"
                                :variant="activity.variant"
                                :window-title="activity.windowTitle"
                                @click="onActivityClicked(activity)" />
                        </template>
                    </li>
                </template>
            </draggable>
            <ActivityBarSeparator v-if="!props.compact" />
            <BNav v-if="!isAnonymous" :vertical="!props.compact" class="flex-nowrap" :class="{ 'p-1': !props.compact }">
                <li v-for="activity in props.specialActivities" :key="activity.id">
                    <ActivityItem
                        v-if="activity.panel"
                        :id="`${activity.id}`"
                        :activity-bar-id="props.activityBarId"
                        :icon="activity.icon"
                        :indicator="activity.indicator"
                        :indicator-variant="activity.indicatorVariant"
                        :is-active="panelActivityIsActive(activity)"
                        :title="activity.title"
                        :tooltip="activity.tooltip"
                        :to="activity.to || ''"
                        :variant="activity.variant"
                        @click="toggleSidebar(activity.id, activity.to)" />
                    <ActivityItem
                        v-else
                        :id="`${activity.id}`"
                        :activity-bar-id="props.activityBarId"
                        :icon="activity.icon"
                        :indicator="activity.indicator"
                        :indicator-variant="activity.indicatorVariant"
                        :is-active="isActiveRoute(activity.to)"
                        :title="activity.title"
                        :tooltip="activity.tooltip"
                        :to="activity.to ?? undefined"
                        :variant="activity.variant"
                        @click="onActivityClicked(activity)" />
                </li>
                <li v-if="isConfigLoaded && config.enable_notification_system">
                    <NotificationItem
                        id="notifications"
                        :activity-bar-id="props.activityBarId"
                        :icon="faBell"
                        :is-active="isActiveSideBar('notifications') || isActiveRoute('/user/notifications')"
                        title="Notifications"
                        @click="toggleSidebar('notifications')" />
                </li>
                <li>
                    <ActivityItem
                        id="settings"
                        :activity-bar-id="props.activityBarId"
                        :icon="props.optionsIcon"
                        :is-active="isActiveSideBar('settings')"
                        :title="props.optionsTitle"
                        :tooltip="props.optionsTooltip"
                        @click="toggleSidebar('settings')" />
                </li>
                <li v-if="isAdmin && showAdmin">
                    <ActivityItem
                        id="admin"
                        :activity-bar-id="props.activityBarId"
                        :icon="faUserCog"
                        :is-active="isActiveSideBar('admin')"
                        title="Admin"
                        tooltip="Administer this Galaxy"
                        variant="danger"
                        @click="toggleSidebar('admin')" />
                </li>
                <li v-if="props.runActivity">
                    <ActivityItem
                        :id="`${props.runActivity.id}`"
                        :activity-bar-id="props.activityBarId"
                        :icon="props.runActivity.icon"
                        :indicator="props.runActivity.indicator"
                        :indicator-variant="props.runActivity.indicatorVariant"
                        :title="props.runActivity.title"
                        :tooltip="props.runActivity.tooltip"
                        :variant="props.runActivity.variant"
                        @click="onActivityClicked(props.runActivity)" />
                </li>
                <li v-if="props.exitActivity">
                    <ActivityItem
                        :id="`${props.exitActivity.id}`"
                        :activity-bar-id="props.activityBarId"
                        :icon="props.exitActivity.icon"
                        :indicator="props.exitActivity.indicator"
                        :indicator-variant="props.exitActivity.indicatorVariant"
                        :title="props.exitActivity.title"
                        :tooltip="props.exitActivity.tooltip"
                        :variant="props.exitActivity.variant"
                        @click="onActivityClicked(props.exitActivity)" />
                </li>
            </BNav>
            <!-- Items of the shell that stay in view at the end of the bar while it scrolls -->
            <div v-if="$slots.pinned" class="activity-bar-pinned">
                <slot name="pinned" />
            </div>
        </div>
        <FlexPanel
            v-if="isSideBarOpen && !hidePanel"
            v-model:reactive-width="sidePanelWidth"
            side="left"
            :collapsible="false"
            :overlay="props.compact">
            <ToolPanel v-if="isActiveSideBar('tools')" />
            <UploadPanel v-else-if="isActiveSideBar('upload')" />
            <InvocationsPanel v-else-if="isActiveSideBar('invocation')" />
            <VisualizationPanel v-else-if="isActiveSideBar('visualizations')" />
            <MultiviewPanel v-else-if="isActiveSideBar('multiview')" />
            <HistoryGraphPanel v-else-if="isActiveSideBar('historygraph')" />
            <ChatHistoryPanel v-else-if="isActiveSideBar('galaxyai')" />
            <NotificationsPanel v-else-if="isActiveSideBar('notifications')" />
            <UserToolPanel v-if="isActiveSideBar('user-defined-tools')" in-panel />
            <InteractiveToolsPanel v-else-if="isActiveSideBar('interactivetools')" />
            <SettingsPanel
                v-else-if="isActiveSideBar('settings')"
                :activity-bar-id="props.activityBarId"
                :heading="localize(props.optionsHeading)"
                :search-placeholder="localize(props.optionsSearchPlaceholder)"
                @activityClicked="(id: string) => emit('activityClicked', id)" />
            <AdminPanel v-else-if="isActiveSideBar('admin')" />
            <slot name="side-panel" :is-active-side-bar="isActiveSideBar"></slot>
        </FlexPanel>
    </div>
</template>

<style lang="scss">
@import "@/style/scss/theme/blue.scss";
@import "@/style/scss/_breakpoints.scss";

.activity-bar {
    background: $panel-bg-color;
    border-right: $border-default;
}

.vertical-overflow::-webkit-scrollbar {
    display: none;
}

.activity-can-drag .activity-item {
    border-radius: $border-radius-extralarge;
    outline: 2px dashed $border-color;
    outline-offset: -3px;
}

.activity-chosen-class {
    background: $brand-secondary;
    border-radius: $border-radius-extralarge;
}

.activity-drag-class {
    display: none;
}

.activity-popper-disabled {
    .popper-element {
        display: none;
    }
}

.panels-enter-active,
.panels-leave-active {
    transition: all 0.3s;
}

.panels-enter-from,
.panels-leave-to {
    transform: translateX(-100%);
}

.vertical-overflow {
    overflow-y: auto;
    overflow-x: hidden;
    scrollbar-width: none;
}

// The `compact` layout. The items are the bar's own ActivityItems, styled here as in the rules above.
.activity-bar-container-compact {
    flex: none;
    min-width: 0;
    background: $panel-bg-color;

    .activity-bar {
        .nav {
            flex: none;
        }

        .activity-item {
            width: $compact-activity-width;
        }

        .nav-title {
            margin-top: 0.25rem;
            // the labels of the bar are the navigation here: not below 12px
            font-size: 0.75rem;
            line-height: 1.15;
            text-align: center;
        }

        .activity-bar-pinned {
            position: sticky;
            z-index: 1;
            display: flex;
            flex: none;
            background: $panel-bg-color;
        }

        @include tall-viewport {
            flex-direction: row;
            width: 100%;
            height: $compact-activity-bar-height;
            overflow-x: auto;
            border-right: none;
            border-top: $border-default;

            .nav {
                flex-direction: row;
                padding: 0.25rem;
            }

            .activity-item {
                height: calc(#{$compact-activity-bar-height} - 0.5rem);
                margin: 0 0.125rem;
                padding: 0.375rem 0.125rem 0;
            }

            .activity-bar-pinned {
                right: 0;
                margin-left: auto;
                border-left: $border-default;
            }
        }

        @include short-viewport {
            flex-direction: column;
            width: $compact-activity-width;
            overflow-y: auto;

            .nav {
                flex-direction: column;
                padding: 0;
            }

            .activity-item {
                margin: 0;
                padding: 0.5rem 0.125rem;
            }

            .activity-bar-pinned {
                bottom: 0;
                margin-top: auto;
                border-top: $border-default;
            }
        }
    }
}
</style>
