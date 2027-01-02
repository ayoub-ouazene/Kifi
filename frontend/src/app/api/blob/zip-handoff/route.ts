import { NextResponse } from "next/server";
import {
  BlobNotFoundError,
  del,
  issueSignedToken,
  presignUrl,
} from "@vercel/blob";

export const runtime = "nodejs";

const BACKEND_API_URL = (
  process.env.API_BASE_URL ??
  process.env.NEXT_PUBLIC_API_BASE_URL ??
  "http://localhost:8000"
).replace(/\/$/, "");

const HANDOFF_TTL_MS = 15 * 60 * 1000;

type AuthResult =
  | { ok: true; userId: string }
  | { ok: false; status: number; detail: string };

type PathValidationResult =
  | { ok: true; pathname: string }
  | { ok: false; status: number; detail: string };

async function authenticateUser(request: Request): Promise<AuthResult> {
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
    return {
      ok: false,
      status: 502,
      detail: "Unable to verify user authentication",
    };
  }

  if (!meRes.ok) {
    return { ok: false, status: 401, detail: "Authentication required" };
  }

  const me = (await meRes.json().catch(() => null)) as { id?: unknown } | null;
  const userId = typeof me?.id === "string" ? me.id.trim() : "";
  if (
    !userId ||
    userId.includes("..") ||
    userId.includes("/") ||
    userId.includes("\\")
  ) {
    return { ok: false, status: 401, detail: "Authentication required" };
  }

  return { ok: true, userId };
}

function validateUserZipPathname(
  rawPathname: unknown,
  userId: string,
): PathValidationResult {
  if (typeof rawPathname !== "string") {
    return { ok: false, status: 400, detail: "Missing blob pathname" };
  }
  const pathname = rawPathname.trim();
  if (
    !pathname ||
    pathname.includes("..") ||
    pathname.includes("\\") ||
    pathname.includes("//")
  ) {
    return { ok: false, status: 400, detail: "Invalid ZIP blob pathname" };
  }

  const expectedPrefix = `kifi-zips/${userId}/`;
  if (!pathname.startsWith(expectedPrefix)) {
    return {
      ok: false,
      status: 403,
      detail: "Blob pathname does not belong to the authenticated user",
    };
  }

  if (
    !pathname.toLowerCase().endsWith(".zip") ||
    pathname.length <= expectedPrefix.length + 4
  ) {
    return { ok: false, status: 400, detail: "Blob pathname must be a .zip file" };
  }

  return { ok: true, pathname };
}

export async function POST(request: Request) {
  const auth = await authenticateUser(request);
  if (!auth.ok) {
    return NextResponse.json({ detail: auth.detail }, { status: auth.status });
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

  let body: { pathname?: unknown };
  try {
    body = (await request.json()) as { pathname?: unknown };
  } catch {
    return NextResponse.json(
      { detail: "Invalid JSON request body" },
      { status: 400 },
    );
  }

  const pathCheck = validateUserZipPathname(body?.pathname, auth.userId);
  if (!pathCheck.ok) {
    return NextResponse.json(
      { detail: pathCheck.detail },
      { status: pathCheck.status },
    );
  }

  try {
    const issued = await issueSignedToken({
      token: blobToken,
      pathname: pathCheck.pathname,
      operations: ["get", "delete"],
      validUntil: Date.now() + HANDOFF_TTL_MS,
    });
    const [{ presignedUrl: downloadUrl }, { presignedUrl: deleteUrl }] =
      await Promise.all([
        presignUrl(issued, {
          operation: "get",
          pathname: pathCheck.pathname,
          access: "private",
        }),
        presignUrl(issued, {
          operation: "delete",
          pathname: pathCheck.pathname,
          access: "private",
        }),
      ]);

    return NextResponse.json({ downloadUrl, deleteUrl });
  } catch {
    return NextResponse.json(
      { detail: "Failed to create temporary download URLs" },
      { status: 502 },
    );
  }
}

export async function DELETE(request: Request) {
  const auth = await authenticateUser(request);
  if (!auth.ok) {
    return NextResponse.json({ detail: auth.detail }, { status: auth.status });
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

  const { searchParams } = new URL(request.url);
  const pathCheck = validateUserZipPathname(
    searchParams.get("pathname"),
    auth.userId,
  );
  if (!pathCheck.ok) {
    return NextResponse.json(
      { detail: pathCheck.detail },
      { status: pathCheck.status },
    );
  }

  try {
    await del(pathCheck.pathname, { token: blobToken });
  } catch (error) {
    if (!(error instanceof BlobNotFoundError)) {
      return NextResponse.json(
        { detail: "Failed to delete temporary ZIP blob" },
        { status: 502 },
      );
    }
  }

  return NextResponse.json({ deleted: true });
}
