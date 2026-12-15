import { MetadataSuggestion } from '@/views/SubmissionPortal/types';

const QUERY_STATE_KEY = 'storage.queryState';
const REFRESH_TOKEN_KEY = 'storage.refreshToken';
const REJECTED_SUGGESTIONS = 'storage.rejectedSuggestions';
const PENDING_SUGGESTIONS = 'storage.pendingSuggestions';
const APP_BANNER_DISMISSAL_KEY = 'storage.appBannerDismissal';

/**
 * The contents of the banner that appears at the top of the Data Portal and Submission Portal UIs.
 */
interface AppBannerContents {
  title: string | null;
  message: string | null;
}

/**
 * A record of the user having dismissed the banner.
 */
interface AppBannerDismissal {
  /** Contents of the banner that was dismissed */
  contents: AppBannerContents;
  /** ISO-8601 timestamp of when the banner was dismissed */
  dismissedAt: string;
}

/**
 * Helper function that returns an `AppBannerDismissal` object
 * reconstructed from data in LocalStorage, or `null` if none is
 * stored or, for any reason, we can't retrieve it or parse it.
 */
function getAppBannerDismissal(): AppBannerDismissal | null {
  try {
    const strOrNull = window.localStorage.getItem(APP_BANNER_DISMISSAL_KEY);
    if (strOrNull === null) {
      return null;
    }

    // Parse and validate the stored data.
    const data: unknown = JSON.parse(strOrNull);
    if (typeof data === 'object' && data !== null) {
      const contents = (data as Partial<AppBannerDismissal>).contents;
      if (
        (typeof contents === 'object' && contents !== null) &&
        (typeof contents.title === 'string' || contents.title === null) &&
        (typeof contents.message === 'string' || contents.message === null)
      ) {
        // Return the data, now that we've validated it.
        return data as AppBannerDismissal;
      }
    }

    return null;
  } catch (e) {
    console.warn("Failed to read from LocalStorage or parse it.", e);
    return null;
  }
}

/**
 * Helper function that records the user's dismissal of a banner having
 * a given combination of title and message.
 */
function setAppBannerDismissal(contents: AppBannerContents) {
  const dismissal: AppBannerDismissal = {
    contents,
    dismissedAt: new Date().toISOString(),
  };
  try {
    window.localStorage.setItem(APP_BANNER_DISMISSAL_KEY, JSON.stringify(dismissal));
  } catch (e) {
    console.warn("Failed to write to LocalStorage.", e);
  }
}

function getQueryState() {
  const state = window.localStorage.getItem(QUERY_STATE_KEY);
  return state ? JSON.parse(state) : null;
}

function setQueryState(state: any) {
  return window.localStorage.setItem(QUERY_STATE_KEY, JSON.stringify(state));
}

function clearQueryState() {
  return window.localStorage.removeItem(QUERY_STATE_KEY);
}

function getRefreshToken() {
  return window.localStorage.getItem(REFRESH_TOKEN_KEY);
}

function setRefreshToken(token: string) {
  return window.localStorage.setItem(REFRESH_TOKEN_KEY, token);
}

function clearRefreshToken() {
  return window.localStorage.removeItem(REFRESH_TOKEN_KEY);
}

/**
 * A class to simplify storing and retrieving objects that are approximately like a Map<string, T> in localStorage.
 */
class StoredMap<T> {
  private readonly storageKey: string;

  /**
   * Create a new StoredMap.
   * @param storageKey The key to use in localStorage.
   */
  constructor(storageKey: string) {
    this.storageKey = storageKey;
  }

  private static joinKeys(keys: string | string[]): string {
    return Array.isArray(keys) ? keys.join('__') : keys;
  }

  /**
   * Get the value associated with the given key from the stored map.
   * @param key
   */
  get(key: string | string[]): T {
    const str = window.localStorage.getItem(this.storageKey);
    const obj = str ? JSON.parse(str) : {};
    return obj[StoredMap.joinKeys(key)];
  }

  /**
   * Set the value associated with the given key in the stored map.
   * @param key
   * @param value
   */
  set(key: string | string[], value: T) {
    const str = window.localStorage.getItem(this.storageKey);
    const obj = str ? JSON.parse(str) : {};
    obj[StoredMap.joinKeys(key)] = value;
    window.localStorage.setItem(this.storageKey, JSON.stringify(obj));
  }
}

const rejectedSuggestions = new StoredMap<string[]>(REJECTED_SUGGESTIONS);
const pendingSuggestions = new StoredMap<MetadataSuggestion[]>(PENDING_SUGGESTIONS);

/**
 * Get the stored rejected suggestions for a given sample set and schema class.
 * @param sampleSetId
 * @param schemaClassName
 */
function getRejectedSuggestions(sampleSetId: string, schemaClassName: string): string[] {
  return rejectedSuggestions.get([sampleSetId, schemaClassName]) || [];
}

/**
 * Set the stored rejected suggestions for a given sample set and schema class.
 * @param sampleSetId
 * @param schemaClassName
 * @param suggestions
 */
function setRejectedSuggestions(sampleSetId: string, schemaClassName: string, suggestions: string[]) {
  rejectedSuggestions.set([sampleSetId, schemaClassName], suggestions);
}

/**
 * Get the stored pending suggestions for a given sample set and schema class.
 * @param sampleSetId
 * @param schemaClassName
 */
function getPendingSuggestions(sampleSetId: string, schemaClassName: string) {
  return pendingSuggestions.get([sampleSetId, schemaClassName]) || [];
}

/**
 * Set the stored pending suggestions for a given sample set and schema class.
 * @param sampleSetId
 * @param schemaClassName
 * @param suggestions
 */
function setPendingSuggestions(sampleSetId: string, schemaClassName: string, suggestions: MetadataSuggestion[]) {
  return pendingSuggestions.set([sampleSetId, schemaClassName], suggestions);
}

export {
  getAppBannerDismissal,
  setAppBannerDismissal,
  getQueryState,
  setQueryState,
  clearQueryState,
  getRefreshToken,
  setRefreshToken,
  clearRefreshToken,
  getRejectedSuggestions,
  setRejectedSuggestions,
  getPendingSuggestions,
  setPendingSuggestions,
};
