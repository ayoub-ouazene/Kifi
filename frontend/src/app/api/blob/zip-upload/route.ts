import { NextResponse } from "next/server";
import { handleUpload, type HandleUploadBody } from "@vercel/blob/client";

export const runtime = "nodejs";

const BACKEND_API_URL = (
  process.env.API_BASE_URL ??
  process.env.NEXT_PUBLIC_API_BASE_URL ??
  "http://localhost:8000"
).replace(/\/$/, "");

const MAX_ZIP_BYTES = 100 * 1024 * 1024;
const ALLOWED_ZIP_CONTENT_TYPES = [
  "application/zip",
  "application/x-zip-compressed",
  "application/octet-stream",
];

class RouteError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function authenticateUser(request: Request): Promise<string> {
  const headers = new Headers();
  const authorization = request.headers.get("authorization");
  if (authorization) {
    headers.set("authorization", authorization);
  }
  const cookie = request.headers.get("cookie");
  if (cookie) {
    headers.set("cookie", cookie);
  }

  let meRes: Response;
  try {
    meRes = await fetch(`${BACKEND_API_URL}/me`, {
      method: "GET",
      headers,
      cache: "no-store",
    });
  } catch {
    throw new RouteError("Unable to verify user authentication", 502);
  }

  if (!meRes.ok) {
    throw new RouteError("Authentication required", 401);
  }

  const me = (await meRes.json().catch(() => null)) as { id?: unknown } | null;
  const userId = typeof me?.id === "string" ? me.id.trim() : "";
  if (
    !userId ||
    userId.includes("..") ||
    userId.includes("/") ||
    userId.includes("\\")
  ) {
    throw new RouteError("Authentication required", 401);
  }

  return userId;
}

function validateUserZipPathname(pathname: string, userId: string): void {
  const trimmed = pathname.trim();
  if (
    !trimmed ||
    trimmed !== pathname ||
    trimmed.includes("..") ||
    trimmed.includes("\\") ||
    trimmed.includes("//")
  ) {
    throw new RouteError("Invalid ZIP upload pathname", 400);
  }

  const expectedPrefix = `kifi-zips/${userId}/`;
  if (!trimmed.startsWith(expectedPrefix)) {
    throw new RouteError("Upload pathname is outside your workspace scope", 403);
  }

  if (
    !trimmed.toLowerCase().endsWith(".zip") ||
    trimmed.length <= expectedPrefix.length + 4
  ) {
    throw new RouteError("Uploaded file must be a valid .zip archive", 400);
  }
}

export async function GET() {
  return NextResponse.json({
    configured: Boolean(process.env.BLOB_READ_WRITE_TOKEN?.trim()),
  });
}

export async function POST(request: Request) {
  let body: HandleUploadBody;
  try {
    body = (await request.json()) as HandleUploadBody;
  } catch {
    return NextResponse.json(
      { detail: "Invalid JSON request body" },
      { status: 400 },
    );
  }

  const blobToken = process.env.BLOB_READ_WRITE_TOKEN?.trim();
  if (!blobToken) {
    return NextResponse.json(
      {
        detail: "Temporary cloud upload storage is not configured.",
        code: "BLOB_NOT_CONFIGURED",
      },
      { status: 503 },
    );
  }

  try {
    const jsonResponse = await handleUpload({
      body,
      request,
      token: blobToken,
      onBeforeGenerateToken: async (pathname) => {
        const userId = await authenticateUser(request);
        validateUserZipPathname(pathname, userId);

        return {
          allowedContentTypes: ALLOWED_ZIP_CONTENT_TYPES,
          maximumSizeInBytes: MAX_ZIP_BYTES,
          addRandomSuffix: true,
          tokenPayload: JSON.stringify({ userId }),
        };
      },
    });

    return NextResponse.json(jsonResponse);
  } catch (error) {
    if (error instanceof RouteError) {
      return NextResponse.json(
        { detail: error.message },
        { status: error.status },
      );
    }
    const message =
      error instanceof Error
        ? error.message
        : "Failed to process blob upload request";
    return NextResponse.json({ detail: message }, { status: 400 });
  }
}
