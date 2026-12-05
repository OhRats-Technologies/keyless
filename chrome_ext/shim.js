// Chrome MV3 exposes promise-based APIs on `chrome`; the shared scripts use the `browser` namespace.
if (typeof globalThis.browser === "undefined") globalThis.browser = chrome;
