export default {
    methods: {
        showToast(message, title, variant, to) {
            this.$bvToast.toast(message, {
                variant,
                title,
                to,
                toaster: "b-toaster-bottom-right",
                appendToast: true,
                solid: true,
            });
        },
    },
    render() {
        return {};
    },
};
