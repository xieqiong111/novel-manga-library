import type { DartRequest, DartResult } from '../core/bridge.js';
import type { SourceAdapter } from './types.js';
export declare function hasLnovel(root: string): boolean;
export declare const encyclopedia: SourceAdapter;
export declare function runEncyclopedia(root: string, req: DartRequest, timeoutMs: number): Promise<DartResult>;
