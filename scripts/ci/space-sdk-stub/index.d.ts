// CI-ONLY stub of @hatch/space-sdk (real package is a local file: dep
// under /opt/hatch, unavailable on GitHub runners). It re-exports the
// panel's real zod and types defineAction generically over the request/
// response schemas, so client ApiResponse types resolve as they do with
// the real SDK. Ctx/db chain are loose (runtime surface not checked in CI).
// Never ship this stub.
export { z } from "zod";
import type { ZodType, infer as ZodInfer } from "zod";

export interface DbChain extends Promise<any[]> {
  select: (...args: any[]) => DbChain;
  insert: (...args: any[]) => DbChain;
  update: (...args: any[]) => DbChain;
  delete: (...args: any[]) => DbChain;
  from: (...args: any[]) => DbChain;
  where: (...args: any[]) => DbChain;
  orderBy: (...args: any[]) => DbChain;
  values: (...args: any[]) => DbChain;
  set: (...args: any[]) => DbChain;
  onConflictDoNothing: (...args: any[]) => DbChain;
  onConflictDoUpdate: (...args: any[]) => DbChain;
  returning: (...args: any[]) => DbChain;
  limit: (...args: any[]) => DbChain;
}

export interface Ctx {
  db<T = any>(): DbChain;
  invalidateQueries: (...args: any[]) => any;
  [key: string]: any;
}

export interface ActionDef<Req extends ZodType = ZodType,
                           Res extends ZodType = ZodType> {
  request: Req;
  response: Res;
  handler: (ctx: Ctx, args: ZodInfer<Req>) => Promise<ZodInfer<Res>>;
}

export type ActionsModule = Record<string, ActionDef>;

export declare function defineAction<Req extends ZodType,
                                     Res extends ZodType>(def: {
  description?: string;
  request: Req;
  response: Res;
  handler: (ctx: Ctx, args: ZodInfer<Req>) => Promise<ZodInfer<Res>>;
}): ActionDef<Req, Res>;
