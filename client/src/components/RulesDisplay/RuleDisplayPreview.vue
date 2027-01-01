<template>
    <li class="rule">
        <span class="rule-display">{{ title }} </span>
        <span v-if="status.warn" class="rule-warning">
            {{ status.warn }}
        </span>
        <span v-if="status.error" class="rule-error">
            <span class="alert-message">{{ status.error }}</span>
        </span>
    </li>
</template>

<script>
import RuleDefs from "components/RuleBuilder/rule-definitions";

export default {
    props: {
        rule: {
            required: true,
            type: Object,
        },
        status: {
            type: Object,
            required: true,
        },
        colHeaders: {
            type: Array,
            required: false,
        },
    },
    computed: {
        title() {
            const ruleType = this.rule.type;
            return RuleDefs.RULES[ruleType].display(this.rule, this.colHeaders);
        },
    },
    methods: {},
};
</script>
