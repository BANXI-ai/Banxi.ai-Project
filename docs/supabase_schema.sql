-- Esquema mínimo para solicitudes manuales de pago y licencias BANXI.
-- El cliente no debe escribir estas tablas directamente. El adaptador usa una
-- credencial de servidor mantenida fuera del navegador y de los archivos fuente.

create extension if not exists pgcrypto;

create table if not exists public.payment_requests (
    id uuid primary key,
    customer_email text not null,
    plan_id text not null,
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
    customer_email text not null,
    plan_id text not null,
    status text not null default 'active'
        check (status in ('active', 'suspended', 'revoked', 'expired')),
    created_at timestamptz not null default now(),
    expires_at timestamptz not null
);

alter table public.payment_requests
    drop constraint if exists payment_requests_license_id_fkey;
alter table public.payment_requests
    add constraint payment_requests_license_id_fkey
    foreign key (license_id) references public.licenses(id);

create index if not exists licenses_code_status_idx
    on public.licenses (code, status);
create index if not exists licenses_expires_at_idx
    on public.licenses (expires_at);
create index if not exists payment_requests_status_created_idx
    on public.payment_requests (status, created_at desc);

-- RLS is enabled by default for these service-only tables. Add narrowly scoped
-- admin policies before exposing any approval UI. The service role bypasses RLS.
alter table public.payment_requests enable row level security;
alter table public.licenses enable row level security;
