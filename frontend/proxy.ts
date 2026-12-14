import { NextRequest, NextResponse } from 'next/server';
import { verifyJWT } from './app/lib/jwt';
import { canAccessPath, homeFor, normalizeRole } from './app/lib/access';

export async function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;

  // Public paths (no auth cookie required)
  const publicExact = ['/login'];
  const publicPrefixes = [
    '/api/login',
    '/api/signup',
    '/api/logout',
    '/api/location',
    '/webhook',
  ];

  const isPublic =
    publicExact.includes(pathname) ||
    publicPrefixes.some((path) => pathname.startsWith(path));

  if (isPublic) {
    return NextResponse.next();
  }

  const token = request.cookies.get('auth-token')?.value;

  if (!token) {
    // API routes get JSON 401; pages redirect to login
    if (pathname.startsWith('/api/')) {
      return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
    }
    const loginUrl = new URL('/login', request.url);
    loginUrl.searchParams.set('callbackUrl', pathname + request.nextUrl.search); // keep ?query (e.g. the Village view's place)
    return NextResponse.redirect(loginUrl);
  }

  const payload = await verifyJWT(token);

  if (!payload) {
    if (pathname.startsWith('/api/')) {
      return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
    }
    const loginUrl = new URL('/login', request.url);
    loginUrl.searchParams.set('callbackUrl', pathname + request.nextUrl.search); // keep ?query (e.g. the Village view's place)
    return NextResponse.redirect(loginUrl);
  }

  // Role gate: the same table that builds the sidebar (app/lib/access.ts).
  const role = normalizeRole(payload.role);
  if (!canAccessPath(role, pathname)) {
    if (pathname.startsWith('/api/')) {
      return NextResponse.json({ error: 'Not available for this account' }, { status: 403 });
    }
    return NextResponse.redirect(new URL(homeFor(role), request.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon.ico).*)'],
};
