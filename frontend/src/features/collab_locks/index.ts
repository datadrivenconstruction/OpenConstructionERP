// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
export {
  acquireLock,
  heartbeatLock,
  releaseLock,
  getEntityLock,
  listMyLocks,
} from './api';
export type {
  AcquireResult,
  CollabLock,
  CollabLockConflict,
} from './api';
export { useEntityLock } from './useEntityLock';
export type {
  EntityLockState,
  UseEntityLockOptions,
  UseEntityLockResult,
} from './useEntityLock';
export {
  usePresenceWebSocket,
} from './usePresenceWebSocket';
export type {
  PresenceEvent,
  PresenceStatus,
  PresenceUser,
  UsePresenceWebSocketResult,
} from './usePresenceWebSocket';
export { PresenceIndicator } from './PresenceIndicator';
export type { PresenceIndicatorProps } from './PresenceIndicator';
export { useLiveSync } from './useLiveSync';
export type { LiveChange, UseLiveSyncOptions, UseLiveSyncResult } from './useLiveSync';
export { PresenceAvatars } from './PresenceAvatars';
export type { PresenceAvatarsProps } from './PresenceAvatars';
