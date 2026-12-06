create table profiles (
  id text primary key, email text, name text, is_admin boolean,
  consented_at timestamptz, created_at timestamptz default now());
create table rooms (
  id text primary key, game text, host_id text, status text, settings jsonb,
  created_at timestamptz, started_at timestamptz, ended_at timestamptz);
create table seats (
  room_id text, seat_no int, kind text check (kind in ('person', 'agent')), user_id text,
  model text, role text, name text, taken_over boolean default false,
  primary key (room_id, seat_no));
create table games (
  id uuid primary key, room_id text, game text, kind text check (kind in ('ai', 'mixed')),
  local_dir text, config jsonb, started_at timestamptz, ended_at timestamptz,
  winner text, reason text);
create table game_events (
  game_id uuid, seq int, ts double precision, type text, data jsonb, visible_to text[],
  primary key (game_id, seq));
create table survey_answers (
  id bigserial primary key, room_id text, game_id uuid, user_id text, answers jsonb,
  created_at timestamptz default now());

alter table profiles enable row level security;
alter table rooms enable row level security;
alter table seats enable row level security;
alter table games enable row level security;
alter table game_events enable row level security;
alter table survey_answers enable row level security;

insert into storage.buckets (id, name, public) values ('game-files', 'game-files', false)
  on conflict do nothing;
