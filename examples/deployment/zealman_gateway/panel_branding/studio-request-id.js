// getRandomValues remains available when the site is opened by its HTTP IP.
export function requestId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte =>
    byte.toString(16).padStart(2, '0')).join('');
}
