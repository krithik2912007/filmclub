import test from 'node:test';
import assert from 'node:assert/strict';

import { evaluateAuthSessionChange } from '../src/lib/authSync.ts';

function makeUser(overrides = {}) {
  return {
    id: 1,
    email: 'user@rec.edu',
    full_name: 'Test User',
    phone: '9999999999',
    role: 'PARTICIPANT',
    is_verified: true,
    is_staff: false,
    is_superuser: false,
    is_event_admin: false,
    is_finance_admin: false,
    is_super_or_tech_admin: false,
    is_operations_staff: false,
    is_checkin_staff: false,
    ...overrides,
  };
}

const SUPER_ADMIN = makeUser({
  id: 1,
  email: 'admin@rec.edu',
  role: 'SUPER_ADMIN',
  is_staff: true,
  is_superuser: true,
  is_event_admin: true,
  is_finance_admin: true,
  is_super_or_tech_admin: true,
  is_operations_staff: true,
  is_checkin_staff: true,
});

const COORDINATOR = makeUser({
  id: 2,
  email: 'coord@rec.edu',
  role: 'EVENT_COORDINATOR',
  is_event_admin: true,
  is_operations_staff: true,
  is_checkin_staff: true,
});

const PARTICIPANT = makeUser({
  id: 3,
  email: 'student@rec.edu',
  role: 'PARTICIPANT',
});

test('admin tab exits Admin Dashboard and notifies when another tab logs in as a participant', () => {
  const res = evaluateAuthSessionChange(SUPER_ADMIN, PARTICIPANT, 'admin', 'cross_tab');
  assert.equal(res.identityChanged, true);
  assert.equal(res.switchedAccount, true);
  assert.equal(res.shouldResetViewState, true);
  assert.equal(res.mustExitView, true);
  assert.match(res.bannerMessage || '', /session changed in another tab/i);
  assert.match(res.bannerMessage || '', /Admin Dashboard/i);
});

test('admin tab stays in Admin Dashboard but resets state when switching to another staff account', () => {
  const res = evaluateAuthSessionChange(SUPER_ADMIN, COORDINATOR, 'admin', 'cross_tab');
  assert.equal(res.switchedAccount, true);
  assert.equal(res.shouldResetViewState, true);
  assert.equal(res.mustExitView, false);
  assert.match(res.bannerMessage || '', /different staff account/i);
});

test('logout in another tab clears Admin Dashboard access and displays logout notice', () => {
  const res = evaluateAuthSessionChange(SUPER_ADMIN, null, 'admin', 'cross_tab');
  assert.equal(res.loggedOut, true);
  assert.equal(res.shouldResetViewState, true);
  assert.equal(res.mustExitView, true);
  assert.match(res.bannerMessage || '', /signed out in another tab/i);
});

test('expired session detected via 401 exits privileged views with session-expired banner', () => {
  const res = evaluateAuthSessionChange(SUPER_ADMIN, null, 'admin', 'auth_error_401');
  assert.equal(res.loggedOut, true);
  assert.equal(res.mustExitView, true);
  assert.match(res.bannerMessage || '', /session has expired/i);
});

test('role demotion of same user forces exit from Admin Dashboard and Scanner', () => {
  const demoted = makeUser({ id: SUPER_ADMIN.id, email: SUPER_ADMIN.email, role: 'PARTICIPANT' });
  const adminRes = evaluateAuthSessionChange(SUPER_ADMIN, demoted, 'admin', 'focus');
  assert.equal(adminRes.identityChanged, false);
  assert.equal(adminRes.roleChanged, true);
  assert.equal(adminRes.shouldResetViewState, true);
  assert.equal(adminRes.mustExitView, true);
  assert.match(adminRes.bannerMessage || '', /permissions changed/i);

  const scanRes = evaluateAuthSessionChange(COORDINATOR, PARTICIPANT, 'checkin', 'cross_tab');
  assert.equal(scanRes.mustExitView, true);
  assert.match(scanRes.bannerMessage || '', /Check-In Scanner/i);
});

test('no-op focus check for unchanged user produces zero reset or banner', () => {
  const res = evaluateAuthSessionChange(SUPER_ADMIN, { ...SUPER_ADMIN }, 'admin', 'focus');
  assert.equal(res.identityChanged, false);
  assert.equal(res.roleChanged, false);
  assert.equal(res.shouldResetViewState, false);
  assert.equal(res.mustExitView, false);
  assert.equal(res.bannerMessage, null);
});

test('login detected in another tab notifies anonymous tab cleanly', () => {
  const res = evaluateAuthSessionChange(null, PARTICIPANT, 'events', 'cross_tab');
  assert.equal(res.loggedIn, true);
  assert.equal(res.shouldResetViewState, true);
  assert.equal(res.mustExitView, false);
  assert.match(res.bannerMessage || '', /signed in from another tab/i);
});

test('logout or 401 expiry while on profile exits view cleanly with banner', () => {
  const logoutRes = evaluateAuthSessionChange(PARTICIPANT, null, 'profile', 'cross_tab');
  assert.equal(logoutRes.loggedOut, true);
  assert.equal(logoutRes.shouldResetViewState, true);
  assert.equal(logoutRes.mustExitView, true);
  assert.match(logoutRes.bannerMessage || '', /signed out in another tab/i);

  const expiredRes = evaluateAuthSessionChange(PARTICIPANT, null, 'profile', 'auth_error_401');
  assert.equal(expiredRes.loggedOut, true);
  assert.equal(expiredRes.mustExitView, true);
  assert.match(expiredRes.bannerMessage || '', /session has expired/i);
});
