// Minimal cross-browser WebExtension API declarations (Chrome MV3 + Firefox MV2/MV3).

interface WebExtTab {
  id?: number;
  windowId?: number;
  index: number;
  active: boolean;
  status?: string;
  title?: string;
  url?: string;
}

interface WebExtTabQuery {
  active?: boolean;
  currentWindow?: boolean;
  lastFocusedWindow?: boolean;
}

interface WebExtTabsApi {
  query(queryInfo: WebExtTabQuery): Promise<WebExtTab[]>;
  update(tabId: number, props: { active?: boolean; url?: string }): Promise<WebExtTab>;
  get(tabId: number): Promise<WebExtTab>;
  goBack(tabId: number): Promise<void>;
  goForward(tabId: number): Promise<void>;
  reload(tabId: number): Promise<void>;
  captureVisibleTab(windowId: number, options: { format: 'jpeg' | 'png'; quality?: number }): Promise<string>;
  create(props: { url?: string; active?: boolean }): Promise<WebExtTab>;
  remove(tabIds: number | number[]): Promise<void>;
  sendMessage<T = unknown>(tabId: number, message: unknown): Promise<T>;
  onActivated: {
    addListener(cb: (activeInfo: { tabId: number; windowId: number }) => void): void;
  };
}

interface WebExtWindowsApi {
  WINDOW_ID_NONE: number;
  update(windowId: number, props: { focused?: boolean }): Promise<unknown>;
  onFocusChanged: {
    addListener(cb: (windowId: number) => void): void;
  };
}

interface WebExtScriptingApi {
  executeScript(injection: { target: { tabId: number }; files: string[] }): Promise<unknown>;
}

interface WebExtActionApi {
  setBadgeText(details: { text: string; tabId?: number }): Promise<void> | void;
  setBadgeBackgroundColor(details: { color: string | [number, number, number, number]; tabId?: number }): Promise<void> | void;
  setTitle?(details: { title: string; tabId?: number }): Promise<void> | void;
  setIcon?(details: { imageData: Record<number, ImageData>; tabId?: number }): Promise<void> | void;
}

interface WebExtRuntimeApi {
  onMessage: {
    addListener(
      cb: (
        message: unknown,
        sender: unknown,
        sendResponse: (response?: unknown) => void,
      ) => boolean | void | Promise<unknown>,
    ): void;
  };
  sendMessage(message: unknown): Promise<unknown>;
}

interface WebExtStorageApi {
  local: {
    get(keys: string | string[]): Promise<Record<string, unknown>>;
    set(items: Record<string, unknown>): Promise<void>;
  };
}

interface WebExtBrowserApi {
  storage?: WebExtStorageApi;
  tabs: WebExtTabsApi;
  windows: WebExtWindowsApi;
  runtime: WebExtRuntimeApi;
  scripting?: WebExtScriptingApi;
  action?: WebExtActionApi;
  browserAction?: WebExtActionApi;
}

declare const browser: WebExtBrowserApi;
declare const chrome: WebExtBrowserApi | undefined;
