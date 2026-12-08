import type { ContentfulStatusCode } from 'hono/utils/http-status';

/** A failure that maps to an HTTP status and a stable machine-readable code. */
export class HttpError extends Error {
  constructor(
    readonly status: ContentfulStatusCode,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}
