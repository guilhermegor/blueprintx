import { NULL_EMITTER } from './log-emitter';
import type { LogEmitter } from './log-emitter';
import type { OtelLoggerLike } from './otel-log-emitter';
import {
  installOtelLogger,
  isCleartextWithCredentials,
  resolveOtlpLogsUrl,
  resolveSignalOverride,
  withOtelLogExport,
} from './otel-log-emitter';

const OTEL_SEVERITY_NUMBER_INFO = 9;

describe('resolveSignalOverride', () => {
  it('prefers a set-but-empty signal value over the generic one', () => {
    expect(resolveSignalOverride('', 'http://generic.example:4318')).toBe('');
  });

  it('falls back to the generic value when the signal value is absent', () => {
    expect(resolveSignalOverride(undefined, 'http://generic.example:4318')).toBe(
      'http://generic.example:4318',
    );
  });
});

describe('resolveOtlpLogsUrl', () => {
  it('appends /v1/logs to a generic-only endpoint', () => {
    expect(resolveOtlpLogsUrl(undefined, 'http://localhost:4318')).toBe(
      'http://localhost:4318/v1/logs',
    );
  });

  it('does not double a trailing slash before appending', () => {
    expect(resolveOtlpLogsUrl(undefined, 'http://localhost:4318/')).toBe(
      'http://localhost:4318/v1/logs',
    );
  });

  it('uses the signal-specific value VERBATIM — no path is appended', () => {
    expect(resolveOtlpLogsUrl('http://localhost:4318/custom/logs/path', undefined)).toBe(
      'http://localhost:4318/custom/logs/path',
    );
  });

  it('a set-but-empty signal value wins and stays empty — no fallback, no path appended', () => {
    expect(resolveOtlpLogsUrl('', 'http://generic.example:4318')).toBe('');
  });

  it('returns empty when neither is set', () => {
    expect(resolveOtlpLogsUrl(undefined, undefined)).toBe('');
  });
});

describe('isCleartextWithCredentials — Node runtime (no window global)', () => {
  it('refuses an off-host http:// endpoint carrying credentials', () => {
    expect(isCleartextWithCredentials('http://collector.example.com:4318', true)).toBe(true);
  });

  it('allows http://localhost carrying credentials — the documented Node local-dev path', () => {
    expect(isCleartextWithCredentials('http://localhost:4318', true)).toBe(false);
  });

  it('allows an off-host http:// endpoint when no credentials are set', () => {
    expect(isCleartextWithCredentials('http://collector.example.com:4318', false)).toBe(false);
  });

  it('allows https:// regardless of host', () => {
    expect(isCleartextWithCredentials('https://collector.example.com:4318', true)).toBe(false);
  });

  it('refuses rather than throws on an unparseable endpoint carrying credentials', () => {
    expect(isCleartextWithCredentials('not a url', true)).toBe(true);
  });
});

describe('isCleartextWithCredentials — browser runtime (CWE-319 redirect hazard)', () => {
  const ORIGINAL_WINDOW = (globalThis as { window?: unknown }).window;

  beforeEach(() => {
    (globalThis as { window?: unknown }).window = {};
  });

  afterEach(() => {
    if (ORIGINAL_WINDOW === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = ORIGINAL_WINDOW;
    }
  });

  it('refuses credentials to an https:// endpoint — the HTTPS-to-HTTP redirect case', () => {
    expect(isCleartextWithCredentials('https://collector.example.com:4318/v1/logs', true)).toBe(
      true,
    );
  });

  it('refuses credentials to http://localhost too — a redirect target need not stay loopback', () => {
    expect(isCleartextWithCredentials('http://localhost:4318/v1/logs', true)).toBe(true);
  });

  it('still allows a request with no credentials — nothing for a redirect to leak', () => {
    expect(isCleartextWithCredentials('https://collector.example.com:4318/v1/logs', false)).toBe(
      false,
    );
  });
});

function isolateOtelEnv(): void {
  const ORIGINAL_ENV = process.env;

  beforeEach(() => {
    process.env = { ...ORIGINAL_ENV };
    delete process.env.OTEL_EXPORTER_OTLP_ENDPOINT;
    delete process.env.OTEL_EXPORTER_OTLP_LOGS_ENDPOINT;
    delete process.env.OTEL_EXPORTER_OTLP_HEADERS;
    delete process.env.OTEL_EXPORTER_OTLP_LOGS_HEADERS;
  });

  afterEach(() => {
    process.env = ORIGINAL_ENV;
  });
}

describe('withOtelLogExport', () => {
  isolateOtelEnv();

  it('returns baseEmitter UNCHANGED when no endpoint is configured', () => {
    const emitter = withOtelLogExport(NULL_EMITTER);
    expect(emitter).toBe(NULL_EMITTER);
  });

  function refusedRun() {
    process.env.OTEL_EXPORTER_OTLP_ENDPOINT = 'http://collector.example.com:4318';
    process.env.OTEL_EXPORTER_OTLP_HEADERS = 'authorization=Bearer secret-token';
    const warnings: string[] = [];
    const spyEmitter = { ...NULL_EMITTER, warn: (m: string) => warnings.push(m) };
    return { emitter: withOtelLogExport(spyEmitter), spyEmitter, warnings };
  }

  it('returns baseEmitter unchanged when the cleartext guard refuses', () => {
    const { emitter, spyEmitter } = refusedRun();
    expect(emitter).toBe(spyEmitter);
  });

  it('warns via baseEmitter when the cleartext guard refuses', () => {
    expect(refusedRun().warnings.some((m) => m.includes('refused'))).toBe(true);
  });

  it('never leaks the credentials into the refusal warning', () => {
    expect(refusedRun().warnings.some((m) => m.includes('secret-token'))).toBe(false);
  });

});

describe('withOtelLogExport forwarding', () => {
  isolateOtelEnv();

  function pendingRun() {
    process.env.OTEL_EXPORTER_OTLP_ENDPOINT = 'http://localhost:4318';
    const calls: Array<[string, Record<string, unknown> | undefined]> = [];
    const spyEmitter: LogEmitter = {
      debug: (m, c) => calls.push([m, c]),
      info: (m, c) => calls.push([m, c]),
      warn: (m, c) => calls.push([m, c]),
      error: (m, c) => calls.push([m, c]),
    };
    const neverSettles = () => new Promise<OtelLoggerLike>(() => undefined);

    const emitter = withOtelLogExport(spyEmitter, neverSettles);
    emitter.info('hello', { key: 'value' });
    return { calls, emitter, spyEmitter };
  }

  it('wraps baseEmitter in a new emitter when an endpoint is configured', () => {
    const { emitter, spyEmitter } = pendingRun();
    expect(emitter).not.toBe(spyEmitter);
  });

  it('forwards every call to baseEmitter immediately, before the installer settles', () => {
    expect(pendingRun().calls).toContainEqual(['hello', { key: 'value' }]);
  });

});

describe('withOtelLogExport with a rejecting installer', () => {
  isolateOtelEnv();

  function rejectingInstaller(reason: string) {
    return () => Promise.reject(new Error(reason));
  }

  async function rejectedRun() {
    process.env.OTEL_EXPORTER_OTLP_ENDPOINT = 'http://localhost:4318';
    const calls: string[] = [];
    const warnings: string[] = [];
    const spyEmitter: LogEmitter = {
      debug: (m) => calls.push(m),
      info: (m) => calls.push(m),
      warn: (m) => {
        calls.push(m);
        warnings.push(m);
      },
      error: (m) => calls.push(m),
    };

    const emitter = withOtelLogExport(spyEmitter, rejectingInstaller('simulated load failure'));
    emitter.info('before settle');
    await new Promise((resolve) => setTimeout(resolve, 0));
    emitter.info('after settle');
    return { calls, warnings };
  }

  it('delivers to baseEmitter before the injected installer REJECTS', async () => {
    expect((await rejectedRun()).calls).toContain('before settle');
  });

  it('still delivers to baseEmitter after the injected installer REJECTS', async () => {
    expect((await rejectedRun()).calls).toContain('after settle');
  });

  it('warns that export was not started when the injected installer REJECTS', async () => {
    expect((await rejectedRun()).warnings.some((m) => m.includes('not started'))).toBe(true);
  });

});

describe('withOtelLogExport with a resolving installer', () => {
  isolateOtelEnv();

  function fakeInstaller(logger: OtelLoggerLike) {
    return () => Promise.resolve(logger);
  }

  async function resolvedRun() {
    process.env.OTEL_EXPORTER_OTLP_ENDPOINT = 'http://localhost:4318';
    const emitted: unknown[] = [];
    const fakeLogger: OtelLoggerLike = { emit: (record) => emitted.push(record) };
    const baseCalls: string[] = [];
    const spyEmitter: LogEmitter = {
      debug: (m) => baseCalls.push(m),
      info: (m) => baseCalls.push(m),
      warn: (m) => baseCalls.push(m),
      error: (m) => baseCalls.push(m),
    };

    const emitter = withOtelLogExport(spyEmitter, fakeInstaller(fakeLogger));
    await new Promise((resolve) => setTimeout(resolve, 0));
    emitter.info('hello', { key: 'value' });
    return { baseCalls, emitted };
  }

  it('keeps forwarding to baseEmitter once the injected installer RESOLVES', async () => {
    expect((await resolvedRun()).baseCalls).toContain('hello');
  });

  it('forwards to the resolved OTel logger too, once the injected installer RESOLVES', async () => {
    expect((await resolvedRun()).emitted).toContainEqual({
      severityText: 'INFO',
      severityNumber: OTEL_SEVERITY_NUMBER_INFO,
      body: 'hello',
      attributes: { key: 'value' },
    });
  });
});

describe('installOtelLogger — real construction, no network export', () => {
  it('never throws synchronously — it returns a Promise', async () => {
    const resultPromise = installOtelLogger('http://localhost:4318/v1/logs', {});
    await resultPromise.catch(() => undefined);
    expect(resultPromise).toBeInstanceOf(Promise);
  });

  it('resolves to an emit-capable logger, or rejects with a defined error', async () => {
    const outcome = await installOtelLogger('http://localhost:4318/v1/logs', {}).then(
      (logger) => typeof logger.emit,
      (error: unknown) => (error === undefined ? 'undefined error' : 'rejected'),
    );
    expect(['function', 'rejected']).toContain(outcome);
  });
});
