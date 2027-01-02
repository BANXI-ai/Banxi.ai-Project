-- Persistencia para pagos manuales Nequi y licencias BANXI.
-- Aplicar en Supabase SQL Editor. El panel servidor usa service role; no
-- expongas esa credencial en el navegador ni en el repositorio.

create table if not exists public.payment_requests (
    id uuid primary key,
    plan_id text not null,
    email text not null,
    user_name text,
    payment_reference text not null,
    amount_cop integer not null check (amount_cop >= 0),
    status text not null default 'pending_manual_review'
        check (status in ('pending_manual_review', 'approved', 'rejected')),
    created_at timestamptz not null default now(),
    reviewed_at timestamptz,
    reviewed_by text,
    license_id uuid
);

create table if not exists public.licenses (
    id uuid primary key,
    payment_request_id uuid not null unique references public.payment_requests(id),
    code text not null unique,
    plan_id text not null,
    email text not null,
    user_name text,
    expires_at timestamptz not null,
    active boolean not null default true,
    created_at timestamptz not null default now()
);

create table if not exists public.user_profiles (
    license_id uuid primary key references public.licenses(id) on delete cascade,
    email text not null default '',
    display_name text not null default '',
    avatar_data text,
    avatar_mime_type text check (avatar_mime_type is null or avatar_mime_type in ('image/png', 'image/jpeg', 'image/webp')),
    updated_at timestamptz not null default now()
);

-- Additive migration for deployments that applied the earlier docs schema,
-- which used customer_email and a text status field for licenses.
alter table public.payment_requests add column if not exists email text;
alter table public.payment_requests add column if not exists user_name text;
alter table public.payment_requests add column if not exists reviewed_at timestamptz;
alter table public.payment_requests add column if not exists reviewed_by text;
alter table public.payment_requests add column if not exists license_id uuid;
alter table public.licenses add column if not exists email text;
alter table public.licenses add column if not exists user_name text;
alter table public.licenses add column if not exists active boolean not null default true;

do $$
begin
    if exists (
        select 1 from information_schema.columns
        where table_schema = 'public' and table_name = 'payment_requests' and column_name = 'customer_email'
    ) then
        execute 'update public.payment_requests set email = coalesce(email, customer_email) where email is null';
        execute 'alter table public.payment_requests alter column customer_email drop not null';
    end if;
    if exists (
        select 1 from information_schema.columns
        where table_schema = 'public' and table_name = 'licenses' and column_name = 'customer_email'
    ) then
        execute 'update public.licenses set email = coalesce(email, customer_email) where email is null';
        execute 'alter table public.licenses alter column customer_email drop not null';
    end if;
    if exists (
        select 1 from information_schema.columns
        where table_schema = 'public' and table_name = 'licenses' and column_name = 'status'
    ) then
        execute 'update public.licenses set active = (status = ''active'')';
    end if;
end $$;

alter table public.payment_requests alter column email set not null;
alter table public.licenses alter column email set not null;

alter table public.payment_requests
    drop constraint if exists payment_requests_license_id_fkey;
alter table public.payment_requests
    add constraint payment_requests_license_id_fkey
    foreign key (license_id) references public.licenses(id);

create index if not exists payment_requests_pending_idx
    on public.payment_requests (status, created_at asc);
create index if not exists licenses_code_active_idx
    on public.licenses (code, active);
create index if not exists licenses_expires_at_idx
    on public.licenses (expires_at);

alter table public.payment_requests enable row level security;
alter table public.licenses enable row level security;
alter table public.user_profiles enable row level security;

-- No client policies are defined: access stays server-side through the service
-- role. Add narrowly scoped policies only if a separate admin client is built.

grant select, insert, update, delete on public.user_profiles to service_role;
