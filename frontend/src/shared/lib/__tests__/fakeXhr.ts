/** A scriptable XMLHttpRequest for upload tests: reports half, then all bytes, then the response. */
export interface FakeXhrScript {
  status: number;
  body: unknown;
  /** Resolve the response only when released, so a test can look at the in-between state. */
  hold?: boolean;
}

export class FakeXhr {
  static script: FakeXhrScript = { status: 201, body: {} };
  static last: FakeXhr | null = null;
  static release: (() => void) | null = null;
  url = '';
  method = '';
  headers: Record<string, string> = {};
  sent: unknown = null;
  status = 0;
  responseText = '';
  aborted = false;
  upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = {
    onprogress: null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;

  open(method: string, url: string) {
    this.method = method;
    this.url = url;
    FakeXhr.last = this;
  }
  setRequestHeader(k: string, v: string) {
    this.headers[k] = v;
  }
  abort() {
    this.aborted = true;
    this.onabort?.();
  }
  send(body: unknown) {
    this.sent = body;
    const total = 1000;
    this.upload.onprogress?.({ lengthComputable: true, loaded: total / 2, total });
    this.upload.onprogress?.({ lengthComputable: true, loaded: total, total });
    const finish = () => {
      if (this.aborted) return;
      this.status = FakeXhr.script.status;
      this.responseText = JSON.stringify(FakeXhr.script.body);
      this.onload?.();
    };
    if (FakeXhr.script.hold) FakeXhr.release = finish;
    else setTimeout(finish, 0);
  }
}

export function resetFakeXhr(script: FakeXhrScript) {
  FakeXhr.script = script;
  FakeXhr.last = null;
  FakeXhr.release = null;
}
