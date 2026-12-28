// CI-only stub, see index.d.ts.
import type { ZodType, infer as ZodInfer } from "zod";

type ActionLike = { request: ZodType; response: ZodType };

export type ApiResponse<T, K extends keyof T> =
  T[K] extends (...args: any[]) => Promise<infer R> ? R
  : T[K] extends { response: infer S }
    ? (S extends ZodType ? ZodInfer<S> : any)
    : any;

export type ApiRequest<T, K extends keyof T> =
  T[K] extends (args: infer A) => Promise<any> ? A
  : T[K] extends { request: infer S }
    ? (S extends ZodType ? ZodInfer<S> : any)
    : any;

export declare function createActionClient<
  T extends Record<string, ActionLike>,
>(): {
  [K in keyof T]: (
    args: T[K]["request"] extends ZodType
      ? ZodInfer<T[K]["request"]>
      : any,
  ) => Promise<
    T[K]["response"] extends ZodType ? ZodInfer<T[K]["response"]> : any
  >;
};

export declare const spaceQueryClient: any;
