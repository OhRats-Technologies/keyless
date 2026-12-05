// EventSource gives up for good on a non-2xx answer (a busy or restarting
// daemon); reopen with backoff.
export function liveSource(url: string, attach: (source: EventSource) => void): void {
  let delay = 1000;
  const open = (): void => {
    const es = new EventSource(url);
    attach(es);
    es.addEventListener('open', () => { delay = 1000; });
    es.addEventListener('error', () => {
      if (es.readyState !== EventSource.CLOSED) return;
      setTimeout(open, delay);
      delay = Math.min(delay * 2, 15000);
    });
  };
  open();
}
