<script lang="ts">
import { computed, defineComponent, onUpdated, ref, useTemplateRef, watch } from 'vue';
import { stateRefs } from '@/store';
import { getAppBannerDismissal, setAppBannerDismissal } from '@/store/localStorage';

export default defineComponent({
  setup() {
    const message = stateRefs.bannerMessage;
    const title = stateRefs.bannerTitle;

    const bannerContents = computed(() => ({
      title: title.value,
      message: message.value,
    }));

    // Whenever the banner contents change (which happens asynchronously, since
    // they get fetched from the server during run time), re-check LocalStorage to
    // determine whether the user has already dismissed a banner having these contents.
    const isDismissed = ref(true);
    watch(bannerContents, (contents) => {
      const dismissal = getAppBannerDismissal();
      isDismissed.value = (
        dismissal !== null &&
        dismissal.contents.title === contents.title &&
        dismissal.contents.message === contents.message
      );
    }, { immediate: true });

    // If we have banner contents (either title or message), and the user hasn't already dismissed a
    // banner having these contents, raise the flag that will cause the banner to be displayed.
    const showAppBanner = computed(() => Boolean(title.value || message.value) && !isDismissed.value);

    /**
     * Helper function that sets the `isDismissed` flag (a ref within this component)
     * and records the dismissal event in LocalStorage.
     */
    function dismissBanner() {
      isDismissed.value = true;
      setAppBannerDismissal(bannerContents.value);
    }

    // Compute the height of the banner on updates and expose it to the parent component as `height`
    const containerElement = useTemplateRef<HTMLDivElement>("container");
    const containerHeight = ref<number>(0);
    onUpdated(() => {
      containerHeight.value = containerElement.value?.offsetHeight || 0;
    })

    return {
      showAppBanner,
      dismissBanner,
      message,
      title,
      height: containerHeight
    };
  },
});
</script>

<template>
  <div ref="container">
    <v-alert
      v-if="showAppBanner"
      :title="title || undefined"
      :text="message || undefined"
      color="blue"
      icon="mdi-information"
      closable
      class="ma-4"
      @click:close="dismissBanner"
    />
  </div>
</template>
