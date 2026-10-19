/**
 * The sync loop controller (F6-02, ADR 0035 D3/D6, S1/S4).
 *
 * Owns the visible sync state: it loads the durable queue, drains on start, on the browser's
 * `online` event (the reconnect story) and on an interval, and reports pending/syncing/failed
 * state for SyncStatus. A failed mutation stays visible with its reason until the user
 * explicitly discards it — never a silent drop. All side effects are injected, so the rules
 * are pinned by tests without IndexedDB or the network; the React wiring (useSyncLoop) is thin.
 */
import { drainDeviceQueue, type SyncSender } from "./sync-worker";
import type { QueuedMutation } from "./sync-store-core";

export interface SyncFailure {
  client_mutation_id: string;
  reason: string;
}

export interface SyncLoopState {
  pending: number;
  syncing: boolean;
  failures: SyncFailure[];
}

export interface SyncLoopDeps {
  deviceId: string;
  loadQueue: () => Promise<QueuedMutation[]>;
  send: SyncSender;
  confirm: (clientMutationId: string) => Promise<void>;
  discard: (clientMutationId: string) => Promise<void>;
  listenOnline: (fn: () => void) => () => void;
  scheduleInterval: (fn: () => void, ms: number) => () => void;
  onStateChange: (state: SyncLoopState) => void;
  drainIntervalMs?: number;
}

export class SyncLoop {
  private readonly deps: SyncLoopDeps;
  private queue: QueuedMutation[] = [];
  private failures: SyncFailure[] = [];
  private syncing = false;
  private started = false;
  private unwire: (() => void)[] = [];

  constructor(deps: SyncLoopDeps) {
    this.deps = deps;
  }

  private emit(): void {
    this.deps.onStateChange({ pending: this.queue.length, syncing: this.syncing, failures: [...this.failures] });
  }

  start(): void {
    if (this.started) return;
    this.started = true;
    this.unwire.push(this.deps.listenOnline(() => this.triggerDrain()));
    this.unwire.push(this.deps.scheduleInterval(() => this.triggerDrain(), this.deps.drainIntervalMs ?? 30_000));
    void (async () => {
      this.queue = await this.deps.loadQueue();
      this.emit();
      this.triggerDrain();
    })();
  }

  triggerDrain(): void {
    if (!this.started || this.syncing) {
      // D3: one drain at a time; the queue is durable, so nothing is lost by skipping.
      return;
    }
    this.syncing = true;
    this.failures = [];
    this.emit();
    void (async () => {
      try {
        const result = await drainDeviceQueue(this.queue, this.deps.deviceId, this.deps.send);
        for (const id of result.confirmedIds) {
          await this.deps.confirm(id);
        }
        this.queue = result.remaining;
        this.failures = result.failed;
      } catch {
        // A rejecting dependency (a storage failure between drain and confirm) must never wedge
        // the loop (S7): the queue is durable and confirmed-but-unconfirmed sends replay
        // harmlessly (the server dedups on client IDs), so the next trigger retries.
      } finally {
        this.syncing = false;
        this.emit();
      }
    })();
  }

  async discard(clientMutationId: string): Promise<void> {
    await this.deps.discard(clientMutationId);
    this.failures = this.failures.filter((f) => f.client_mutation_id !== clientMutationId);
    this.queue = this.queue.filter((m) => m.client_mutation_id !== clientMutationId);
    this.emit();
  }

  stop(): void {
    for (const unwire of this.unwire) {
      unwire();
    }
    this.unwire = [];
    this.started = false;
  }
}
