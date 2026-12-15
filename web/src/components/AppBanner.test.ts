import { render } from '@/test/setup';
import { screen, waitFor } from '@testing-library/vue';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import AppBanner from './AppBanner.vue';
import { stateRefs } from '@/store';
import { getAppBannerDismissal, setAppBannerDismissal } from '@/store/localStorage';

// Note: These strings are a homage to a former teammate. You can change them whenever you want.
const BANNER_TITLE = 'Your future starts now';
const BANNER_MESSAGE = 'George Michael';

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
      contents: {
        title: BANNER_TITLE,
        message: BANNER_MESSAGE,
      },
      dismissedAt: expect.any(String),
    });
    
    // Confirm the timestamp parses into a valid JavaScript `Date` object.
    expect(new Date(dismissal!.dismissedAt).getTime()).not.toBeNaN();
  });

  test('Preserves banner title and message containing special characters in LocalStorage', async () => {
    const user = userEvent.setup();
    const specialTitle = 'Quotes "here" and \'there\'';
    const specialMessage = 'Line 1\nLine 2 with emoji 🧬';
    stateRefs.bannerTitle.value = specialTitle;
    stateRefs.bannerMessage.value = specialMessage;

    render(AppBanner);
    await user.click(await screen.findByRole('button', { name: 'Close' }));

    const dismissal = getAppBannerDismissal();
    expect(dismissal?.contents).toEqual({
      title: specialTitle,
      message: specialMessage,
    });
  });

  test('Does not render a banner whose contents the user has already dismissed', async () => {
    setAppBannerDismissal({ title: BANNER_TITLE, message: BANNER_MESSAGE });
    stateRefs.bannerTitle.value = BANNER_TITLE;
    stateRefs.bannerMessage.value = BANNER_MESSAGE;

    render(AppBanner);

    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });

  test('Renders the banner if its contents differ from the dismissed one', async () => {
    setAppBannerDismissal({ title: 'Other title', message: 'Other message' });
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

  test.each([
    'null',
    '123',
    '"potato"',
    'true',
    '[]',
    '{}',
    '{"contents":null}',
    '{"contents":[]}',
    '{"contents":{}}',
    '{"contents":{"title":123,"message":"mozzarella"}}',
    '{"contents":{"title":"spaghetti","message":123}}',
  ])(
    'Returns null when LocalStorage contains invalid dismissal object: %s',
    (raw) => {
      window.localStorage.setItem('storage.appBannerDismissal', raw);
      expect(getAppBannerDismissal()).toBeNull();
    },
  );

  test('Returns null when reading LocalStorage throws', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('Access denied', 'SecurityError');
    });
    expect(getAppBannerDismissal()).toBeNull();
  });

  test('Returns the parsed dismissal object when valid, even with a null property value', () => {
    const raw = JSON.stringify({
      contents: { title: null, message: BANNER_MESSAGE },
      dismissedAt: '2026-12-14T00:00:00.000Z',
    });
    window.localStorage.setItem('storage.appBannerDismissal', raw);
    expect(getAppBannerDismissal()).toEqual({
      contents: { title: null, message: BANNER_MESSAGE },
      dismissedAt: '2026-12-14T00:00:00.000Z',
    });
  });
});
