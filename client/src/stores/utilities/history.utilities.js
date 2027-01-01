import { set } from "vue";

/* This function merges the existing data with new incoming data. */
export function mergeArray(id, payload, items, itemKey) {
    if (!items[id]) {
        set(items, id, []);
    }
    const itemArray = items[id];
    for (const item of payload) {
        const itemIndex = item[itemKey];
        if (itemArray[itemIndex]) {
            mergeItem(itemArray, itemIndex, item);
        } else {
            set(itemArray, itemIndex, item);
        }
    }
}

/**
 * Several items can have the same `hid`, for example a dataset and its converted versions, or a failed dataset
 * and that of a rerun which replaced it. The main one has the others as its `sub_items`.
 */
function mergeItem(itemArray, itemIndex, newItem) {
    const localItem = itemArray[itemIndex];
    const group = [localItem, ...(localItem.sub_items ?? [])];
    const knownItem = group.find(({ id }) => id === newItem.id);
    if (knownItem) {
        updateItem(knownItem, newItem);
    } else {
        group.push(newItem);
    }

    const mainItem = chooseMainItem(group, localItem, knownItem ?? newItem);
    if (knownItem && mainItem === localItem) {
        // The group stays as it is. Setting it again would rebuild the whole list of items on each update.
        return;
    }
    group.forEach((item) => set(item, "sub_items", item === mainItem ? group.filter((i) => i !== mainItem) : []));
    set(itemArray, itemIndex, mainItem);
}

function updateItem(item, newItem) {
    Object.keys(item).forEach((key) => {
        // Maybe it's ok to overwrite the `sub_items` key here because that
        // array might contain items not returned for current filter?
        if (key !== "sub_items") {
            item[key] = newItem[key];
        }
    });
}

/** Choose between the main item so far and the one that was just merged, but prefer a visible item to a hidden one. */
function chooseMainItem(group, localItem, mergedItem) {
    const replacesLocalItem =
        mergedItem !== localItem &&
        // 1: `localItem` is not in the `payload` (for filter)
        (new Date(mergedItem.create_time) < new Date(localItem.create_time) ||
            // 2: `localItem` has fewer keys than the new item
            Object.keys(localItem).length < Object.keys(mergedItem).length);
    const mainItem = replacesLocalItem ? mergedItem : localItem;
    return mainItem.visible ? mainItem : (group.find(({ visible }) => visible) ?? mainItem);
}
