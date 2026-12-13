import { render } from '@/test/setup';
import { screen, waitFor } from '@testing-library/vue';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, test } from 'vitest';
import AppBanner from './AppBanner.vue';
import { stateRefs } from '@/store';
import { getAppBannerDismissal, setAppBannerDismissal } from '@/store/localStorage';
import { base64Decode, base64Encode } from '@/utils';

// Note: These strings are a homage to a former teammate. You can change them whenever you want.
const BANNER_TITLE = 'Your future starts now';
const BANNER_MESSAGE = 'George Michael';

/**
 * Encodes banner contents the same way `AppBanner.vue` does.
 */
function encodeBannerContents(title: string | null, message: string | null) {
  return base64Encode(JSON.stringify([title, message]));
}

// Before each test runs, clear LocalStorage and reset the banner title/message state.
beforeEach(() => {
  window.localStorage.clear();
  stateRefs.bannerTitle.value = null;
  stateRefs.bannerMessage.value = null;
});

describe('AppBanner.vue', () => {
  test('Renders the banner when the store contains banner contents', async () => {
    // Populate the banner title and message state.
    stateRefs.bannerTitle.value = BANNER_TITLE;
    stateRefs.bannerMessage.value = BANNER_MESSAGE;

    render(AppBanner);

    expect(await screen.findByText(BANNER_TITLE)).toBeInTheDocument();
    expect(screen.getByText(BANNER_MESSAGE)).toBeInTheDocument();
  });

  test('Does not render a banner when the store contains no banner contents', () => {
    render(AppBanner);

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('Renders a close button', async () => {
    stateRefs.bannerTitle.value = BANNER_TITLE;
    stateRefs.bannerMessage.value = BANNER_MESSAGE;

    render(AppBanner);

    expect(await screen.findByRole('button', { name: 'Close' })).toBeInTheDocument();
  });

  test('Hides the banner and records the dismissal when the user clicks the close button', async () => {
    const user = userEvent.setup();
    stateRefs.bannerTitle.value = BANNER_TITLE;
    stateRefs.bannerMessage.value = BANNER_MESSAGE;

    render(AppBanner);
    await user.click(await screen.findByRole('button', { name: 'Close' }));

    await waitFor(() => {
      // Note: This assumes there's only one item whose role is "alert" in the (test) DOM.
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    const dismissal = getAppBannerDismissal();
    expect(dismissal).toEqual({
      contents: encodeBannerContents(BANNER_TITLE, BANNER_MESSAGE),
      dismissedAt: expect.any(String),
    });
    
    // Confirm the timestamp parses into a valid JavaScript `Date` object.
    expect(new Date(dismissal!.dismissedAt).getTime()).not.toBeNaN();
  });

  test('Records the banner title and message in a format from which we can retrieve the original values', async () => {
    const user = userEvent.setup();
    stateRefs.bannerTitle.value = BANNER_TITLE;
    stateRefs.bannerMessage.value = BANNER_MESSAGE;

    render(AppBanner);
    await user.click(await screen.findByRole('button', { name: 'Close' }));

    const dismissal = getAppBannerDismissal();
    expect(JSON.parse(base64Decode(dismissal!.contents))).toEqual([BANNER_TITLE, BANNER_MESSAGE]);
  });

  test('Does not render a banner whose contents the user has already dismissed', async () => {
    setAppBannerDismissal(encodeBannerContents(BANNER_TITLE, BANNER_MESSAGE));
    stateRefs.bannerTitle.value = BANNER_TITLE;
    stateRefs.bannerMessage.value = BANNER_MESSAGE;

    render(AppBanner);

    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });

  test('Renders the banner if its contents differ from the dismissed one', async () => {
    setAppBannerDismissal(encodeBannerContents('Other title', 'Other message'));
    stateRefs.bannerTitle.value = BANNER_TITLE;
    stateRefs.bannerMessage.value = BANNER_MESSAGE;

    render(AppBanner);

    expect(await screen.findByText(BANNER_TITLE)).toBeInTheDocument();
    expect(screen.getByText(BANNER_MESSAGE)).toBeInTheDocument();
  });

  test('Re-renders the banner when banner content changes after dismissal', async () => {
    const user = userEvent.setup();
    stateRefs.bannerTitle.value = BANNER_TITLE;
    stateRefs.bannerMessage.value = BANNER_MESSAGE;

    render(AppBanner);
    await user.click(await screen.findByRole('button', { name: 'Close' }));

    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    const updatedTitle = 'Updated banner title';
    const updatedMessage = 'Updated banner message';
    stateRefs.bannerTitle.value = updatedTitle;
    stateRefs.bannerMessage.value = updatedMessage;

    expect(await screen.findByText(updatedTitle)).toBeInTheDocument();
    expect(screen.getByText(updatedMessage)).toBeInTheDocument();
  });
});

describe('getAppBannerDismissal', () => {
  test('Returns null when LocalStorage contains invalid JSON', () => {
    window.localStorage.setItem('storage.appBannerDismissal', '{');
    expect(getAppBannerDismissal()).toBeNull();
  });

  test.each(['null', '123', '"text"', 'true', '[]', '{}', '{"contents":123}'])(
    'Returns null when LocalStorage contains invalid dismissal object: %s',
    (raw) => {
      window.localStorage.setItem('storage.appBannerDismissal', raw);
      expect(getAppBannerDismissal()).toBeNull();
    },
  );
});

describe('base64Encode / base64Decode', () => {
  test('Can be used to go back and forth (ASCII)', () => {
    const value = 'hello, world';
    expect(base64Decode(base64Encode(value))).toEqual(value);
  });

  test('Can be used to go back and forth (Unicode)', () => {
    const value = "Here's an emoji 🧬!";
    expect(base64Decode(base64Encode(value))).toEqual(value);
  });
});
