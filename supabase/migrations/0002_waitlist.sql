create table waitlist (
  email text primary key, joined_at timestamptz, invited_at timestamptz);

alter table waitlist enable row level security;
