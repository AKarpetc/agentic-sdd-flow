/** A saved link. `createdAt` is an ISO-8601 UTC timestamp. */
export interface Bookmark {
  id: string;
  url: string;
  title: string;
  tags: string[];
  createdAt: string;
}
