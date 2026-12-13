<script lang="ts">
import { computed, defineComponent, onUpdated, ref, useTemplateRef, watch } from 'vue';
import { stateRefs } from '@/store';
import { getAppBannerDismissal, setAppBannerDismissal } from '@/store/localStorage';
import { base64Encode } from '@/utils';

export default defineComponent({
  setup() {
    const message = stateRefs.bannerMessage;
    const title = stateRefs.bannerTitle;

    // Base64-encode the banner title and message so that they can be compared against
    // any stored in LocalStorage (that's where we keep track of the contents of the
    // banner that the user most recently dismissed).
    const encodedContents = computed(() => base64Encode(JSON.stringify([title.value, message.value])));

    // Whenever the base64-encoded contents change (which happens asynchronously, since
    // they get fetched from the server during run time), re-check LocalStorage to
    // determine whether the user has already dismissed a banner having these contents.
    const isDismissed = ref(true);
    watch(encodedContents, (encContents) => {
      const dismissal = getAppBannerDismissal();
      isDismissed.value = dismissal !== null && dismissal.contents === encContents;
    }, { immediate: true });

    // If the user hasn't already dismissed a banner having these contents, show the banner.
    const showAppBanner = computed(() => Boolean(message.value || title.value) && !isDismissed.value);

    /**
     * Helper function that sets the `isDismissed` flag (a ref within this component)
     * and records the dismissal event in LocalStorage.
     */
    function dismissBanner() {
      isDismissed.value = true;
      setAppBannerDismissal(encodedContents.value);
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
