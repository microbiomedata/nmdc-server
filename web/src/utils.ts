import { cloneDeep } from 'lodash';
import protobufjs from 'protobufjs';
import NmdcSchema from 'nmdc-schema/nmdc_materialized_patterns.json';

import { Condition } from '@/data/api';
import descriptor from '@/data/protobuf-descriptor.json';
import gold from '@/assets/GOLD.png';
import img from '@/assets/IMG.png';
import emsl from '@/assets/EMSL.png';
import moment from 'moment';

const QueryParams = protobufjs.Root.fromJSON(descriptor).lookupType('nmdc.QueryParams');

/**
 * Convert an ArrayBuffer to a base6 encoded string using URL-safe characters since the result will
 * be used in a URL query param.
 * See: https://www.rfc-editor.org/rfc/rfc4648#section-5
 * @param buffer
 */
function arrayBufferToBase64Urlencoded(buffer: Iterable<number>) {
  let binary = '';
  const bytes = new Uint8Array(buffer);
  const len = bytes.byteLength;
  for (let i = 0; i < len; i += 1) {
    binary += String.fromCharCode(bytes[i]!);
  }
  const base64 = window.btoa(binary);
  return base64
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '');
}

/**
 * Convert a base64 encoded string using URL-safe characters to an ArrayBuffer.
 * @param base64Urlencoded
 */
function base64UrlencodedToArrayBuffer(base64Urlencoded: string) {
  const base64 = base64Urlencoded
    .replace(/-/g, '+')
    .replace(/_/g, '/');
  return new Uint8Array(window.atob(base64).split('').map((c) => c.charCodeAt(0)));
}

/**
 * Helper function that encodes a Unicode string into its base64-encoded counterpart.
 * Note: `window.btoa`, as is, does not support the full Unicode character set.
 * Docs: https://developer.mozilla.org/en-US/docs/Web/API/Window/btoa#unicode_strings
 */
export function base64Encode(value: string): string {
  const bytes = new TextEncoder().encode(value);
  let binaryString = '';
  bytes.forEach((byte) => {
    binaryString += String.fromCharCode(byte);
  });
  return window.btoa(binaryString);
}

/**
 * Helper function that decodes a Unicode string from its base64-encoded counterpart.
 * Docs: https://developer.mozilla.org/en-US/docs/Web/API/Window/btoa#unicode_strings
 */
export function base64Decode(base64EncodedStr: string): string {
  const binary = window.atob(base64EncodedStr);
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

/**
 * If the query contains conditions, encode them as a protobuf message, put the result into the
 * q parameter, and remove the conditions parameter.
 */
export function stringifyQuery(params: any) {
  // Make a shallow copy of the params object so we don't modify the original
  const queryParams = { ...params };
  if ('conditions' in queryParams) {
    if (queryParams.conditions.length) {
      const clone = cloneDeep(queryParams);
      clone.conditions.forEach((c: Condition) => {
        c.value = JSON.stringify(c.value);
      });
      // https://github.com/protobufjs/protobuf.js/issues/1261#issuecomment-667430623
      const msg = QueryParams.fromObject(clone);
      const u8a = QueryParams.encode(msg).finish();

      queryParams.q = arrayBufferToBase64Urlencoded(u8a);
    }
    delete queryParams.conditions;
  }
  const queryParamsString = new URLSearchParams(queryParams).toString();
  return queryParamsString ? `${queryParamsString}` : '';
}

/**
 * If the query contains a q parameter, decode it into the conditions parameter.
 */
export function parseQuery(q: string) {
  const params = new URLSearchParams(q);
  const parsed = Object.fromEntries(params.entries());
  if (params.has('q')) {
    const u8a = base64UrlencodedToArrayBuffer(params.get('q')!);
    const msg = QueryParams.decode(u8a);
    const obj = QueryParams.toObject(msg, { enums: String });
    obj.conditions.forEach((c: Condition) => {
      // @ts-ignore
      c.value = JSON.parse(c.value);
    });
    parsed.conditions = obj.conditions;
  }
  return parsed;
}

/**
 * Download a given JSON object as a file with the given filename.
 */
export function downloadJson(json: object, filename: string) {
  const dataStr = 'data:text/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(json, null, 2));
  const downloadAnchorNode = document.createElement('a');
  downloadAnchorNode.setAttribute('href', dataStr);
  downloadAnchorNode.setAttribute('download', filename);
  document.body.appendChild(downloadAnchorNode);
  downloadAnchorNode.click();
  downloadAnchorNode.remove();
}

/**
 * Download a given Blob as a file with the given filename.
 */
export function downloadBlob(blob: Blob, filename: string) {
  const url = window.URL.createObjectURL(blob);
  const downloadAnchorNode = document.createElement('a');
  downloadAnchorNode.setAttribute('href', url);
  downloadAnchorNode.setAttribute('download', filename);
  document.body.appendChild(downloadAnchorNode);
  downloadAnchorNode.click();
  downloadAnchorNode.remove();
  window.URL.revokeObjectURL(url);
}

/**
 * Get the logo image for a given identifier name.
 * Note that EMSL identifiers are not guaranteed to be prefixed with "emsl",
 * so it is possible that an EMSL identifier will not be recognized and will return null.
 * If the caller knows exactly which image it wants, it can pass the exact string prefix (e.g. 'emsl') as the argument.
 */
export function getIdentifierImage(name: string) {
  if (name.startsWith('gold')) {
    return gold;
  } else if (name.startsWith('img')) {
    return img;
  } else if (name.startsWith('emsl')) {
    return emsl;
  }
  return null;
}

export function snakeToSentenceCase(snakeCase: string): string {
  const words = snakeCase.split('_');
  const capitalizedWords = words.map((word) => word.charAt(0).toUpperCase() + word.slice(1));
  return capitalizedWords.join(' ');
}

export function snakeToLowercase(snakeCase: string): string {
  return snakeCase.replace(/_/g, ' ').toLowerCase();
}

/**
 * Get the URL for an ENVO, PO, or UBERON term given its identifier.
 */
export function getEnvUrl(envId: string): string {
  const request = `http://purl.obolibrary.org/obo/${envId.replace(':', '_')}`;
  let apiUrl = '';
  if (envId.startsWith('ENVO')) {
    apiUrl = 'https://www.ebi.ac.uk/ols4/ontologies/envo/classes/';
  } else if (envId.startsWith('PO')) {
    apiUrl = 'https://www.ebi.ac.uk/ols4/ontologies/po/classes/';
  } else if (envId.startsWith('UBERON')) {
    apiUrl = 'https://www.ebi.ac.uk/ols4/ontologies/uberon/classes/';
  }
  return `${apiUrl}${encodeURIComponent(request)}`;
}

export function formatEnvItem(envItem: { id: string; label: string; data?: string }): string {
  if (!envItem) {
    return '-';
  }
  const { id, label } = envItem;
  return `${label} (${id})`;
}

export function formatStringOrList(value: string | string[] | undefined): string {
  if (Array.isArray(value)) {
    return value.join(', ');
  }
  return value || '-';
};

/**
 * Get the human-readable slot name from the NMDC schema for a given slot property name.
 * Default to converting snake_case to Sentence Case if no title is found in the schema.
 */
export function formatSlotLabel(slotName: string): string {
  const schemaSlot = NmdcSchema.slots[slotName as keyof typeof NmdcSchema.slots];
  if (schemaSlot && 'title' in schemaSlot) {
    return schemaSlot.title;
  }
  return snakeToSentenceCase(slotName);
}

/**
 * Format slot values for display in the UI.
 * Specially handles values that use `has_numeric_value`, `has_unit`, and `has_raw_value` properties,
 * as well as arrays of values.
 * Note that this function is not currently exhaustive in its handling of all possible slot value types.
 */
export function formatSlotValue(value: any): string {
  if (value === null || value === undefined) {
    return '-';
  }
  if (Array.isArray(value)) {
    return value.reduce((acc, curr) => {
      if (typeof curr === 'object' && curr.has_unit && curr.has_numeric_value) {
        return `${acc}${curr.has_numeric_value} ${curr.has_unit}, `;
      }
      if (typeof curr === 'object' && curr.has_raw_value) {
        return `${acc}${curr.has_raw_value}, `;
      }
      if (typeof curr === 'object') {
        return `${acc}${JSON.stringify(curr)}, `;
      }
      return `${acc}${String(curr)}, `;
    }, '').slice(0, -2);
  }
  if (typeof value === 'object' && value.has_unit && value.has_numeric_value) {
    if (value.has_unit === '1') {
      return String(value.has_numeric_value);
    }
    return `${value.has_numeric_value} ${value.has_unit}`;
  }
  if (typeof value === 'object' && value.has_raw_value) {
    return value.has_raw_value;
  }
  if (typeof value === 'object') {
    return JSON.stringify(value);
  }
  return String(value);
}

export function formatDatetime(dateString: string | undefined): string {
  if (!dateString) {
    return '-';
  }
  return moment(dateString).format('YYYY-MM-DD, HH:mm');
}

export type BadgeKey = keyof typeof NmdcSchema.enums.MetadataBadgeEnum.permissible_values;

interface BadgeSchema {
  text: string;
  description: string;
  title: string;
  see_also: string[];
}

export function getBadgeSchema(badge: string): BadgeSchema | undefined {
  return NmdcSchema.enums.MetadataBadgeEnum.permissible_values[badge as BadgeKey];
}

export function getBadgeTitle(badge: string): string {
  const badgeSchema = getBadgeSchema(badge);
  return badgeSchema?.title || snakeToSentenceCase(badge);
}