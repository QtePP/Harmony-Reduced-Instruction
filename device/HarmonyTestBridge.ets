// Include only in a test build. A single app process owns this mailbox.
import { common } from '@kit.AbilityKit';
import { fileIo as fs } from '@kit.CoreFileKit';

interface Request {
  protocol: string;
  request_id: string;
  session: string;
  action: string;
  expires_ms: number;
}

interface TestEvent {
  seq: number;
  device_ms: number;
  channel: string;
  event: string;
  module: string;
  slot: string;
}

interface Reply {
  protocol: string;
  request_id: string;
  session: string;
  action: string;
  status: string;
  device_ms: number;
  events: TestEvent[];
  dropped: number;
}

export class HarmonyTestBridge {
  private root: string = '';
  private timer: number = -1;
  private scanning: boolean = false;
  private active: string = '';
  private deadline: number = 0;
  private buffer: TestEvent[] = [];
  private count: number = 0;
  private overflow: number = 0;

  async start(context: common.ApplicationContext): Promise<void> {
    if (!context.applicationInfo.debug || this.timer >= 0) {
      return;
    }
    this.root = context.filesDir + '/harmony_device';
    try {
      if (!(await fs.access(this.root))) {
        await fs.mkdir(this.root, true);
      }
    } catch {
      throw new Error('Test mailbox is unavailable');
    }
    this.timer = setInterval(() => {
      this.scan();
    }, 250);
  }

  stop(): void {
    if (this.timer >= 0) {
      clearInterval(this.timer);
    }
    this.timer = -1;
    this.clearSession();
  }

  private clearSession(): void {
    this.active = '';
    this.buffer = [];
    this.count = 0;
    this.overflow = 0;
    this.deadline = 0;
  }

  // Call at a verified reporting boundary. Do not pass free text, account IDs or full payloads.
  record(channel: string, event: string, moduleName: string, slot: string): void {
    if (this.active.length === 0 || Date.now() >= this.deadline) {
      return;
    }
    const code: RegExp = /^[A-Za-z0-9_.-]{1,48}$/;
    if (!['OPERATION', 'MAINTENANCE', 'H5'].includes(channel) ||
      !code.test(event) || !code.test(moduleName) || !code.test(slot)) {
      return;
    }
    this.count += 1;
    const entry: TestEvent = {
      seq: this.count, device_ms: Date.now(), channel: channel, event: event, module: moduleName, slot: slot
    };
    this.buffer.push(entry);
    if (this.buffer.length > 128) {
      this.buffer.shift();
      this.overflow += 1;
    }
  }

  private answer(req: Request): Reply {
    const stamp = Date.now();
    if (stamp >= this.deadline) {
      this.clearSession();
    }
    const reply: Reply = {
      protocol: 'harmony-device/1', request_id: req.request_id, session: req.session,
      action: req.action, status: 'ok', device_ms: stamp, events: [], dropped: 0
    };
    if (stamp >= req.expires_ms) {
      reply.status = 'expired';
    } else if (req.action === 'ping') {
      return reply;
    } else if (req.action === 'begin') {
      if (this.active.length !== 0) {
        reply.status = 'busy';
      } else {
        this.active = req.session;
        this.deadline = stamp + 600000;
      }
    } else if (req.session !== this.active) {
      reply.status = 'no_session';
    } else {
      reply.events = this.buffer.slice();
      reply.dropped = this.overflow;
      if (req.action === 'end') {
        this.clearSession();
      }
    }
    return reply;
  }

  private async handle(name: string): Promise<void> {
    try {
      const path = this.root + '/' + name;
      const req = JSON.parse(await fs.readText(path, { length: 1024 })) as Request;
      if (req.protocol !== 'harmony-device/1' || typeof req.request_id !== 'string' ||
        name !== 'hdev_req_' + req.request_id + '.json' ||
        !['ping', 'begin', 'poll', 'end'].includes(req.action) ||
        typeof req.session !== 'string' || typeof req.expires_ms !== 'number' ||
        (req.action === 'ping' ? req.session !== '' : !/^[A-Za-z0-9_.-]{1,64}$/.test(req.session))) {
        return;
      }
      await fs.unlink(path);
      if (this.timer < 0 || req.expires_ms <= Date.now()) {
        return;
      }
      const body = JSON.stringify(this.answer(req));
      const target = this.root + '/hdev_ack_' + req.request_id + '.json';
      const file = await fs.open(target + '.part', fs.OpenMode.CREATE | fs.OpenMode.WRITE_ONLY | fs.OpenMode.TRUNC);
      try {
        const written = await fs.write(file.fd, body);
        if (written !== body.length) {
          throw new Error('Incomplete test response');
        }
      } finally {
        await fs.close(file);
      }
      await fs.rename(target + '.part', target);
    } catch {
      // The sender may still be writing or may have cancelled the request.
      return;
    }
  }

  private async scan(): Promise<void> {
    if (this.scanning) {
      return;
    }
    this.scanning = true;
    try {
      if (this.active.length > 0 && Date.now() >= this.deadline) {
        this.clearSession();
      }
      const files = await fs.listFile(this.root);
      for (const name of files) {
        if (/^hdev_req_[0-9a-f]{32}\.json$/.test(name)) {
          await this.handle(name);
        } else if (/^hdev_ack_[0-9a-f]{32}\.json(\.part)?$/.test(name)) {
          const file = this.root + '/' + name;
          const st = await fs.stat(file);
          if (Date.now() - st.mtime * 1000 > 120000) {
            await fs.unlink(file);
          }
        }
      }
    } catch {
      // No business operation depends on this optional testing channel.
    } finally {
      this.scanning = false;
    }
  }
}

export const harmonyTestBridge: HarmonyTestBridge = new HarmonyTestBridge();
