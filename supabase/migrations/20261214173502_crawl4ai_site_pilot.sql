-- Checkpoint privado do piloto. Não altera contatos, CRM nem verificações.
CREATE TABLE public.pharmaleads_site_pilots (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL DEFAULT auth.uid(),
    site_limit integer NOT NULL CHECK (site_limit BETWEEN 1 AND 200),
    manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'array'
                                  AND jsonb_array_length(manifest) = site_limit),
    state text NOT NULL DEFAULT 'preparing'
        CHECK (state IN ('preparing','running','completed','partial','cancelled','failed')),
    summary jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(summary) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, owner_id)
);
CREATE TABLE public.pharmaleads_site_pilot_items (
    pilot_id uuid NOT NULL,
    owner_id uuid NOT NULL DEFAULT auth.uid(),
    domain text NOT NULL CHECK (length(domain) BETWEEN 1 AND 253),
    site text NOT NULL CHECK (length(site) BETWEEN 1 AND 2048),
    lead_key text NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal BETWEEN 0 AND 199),
    baseline jsonb NOT NULL CHECK (jsonb_typeof(baseline) = 'object'),
    results jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(results) = 'object'),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','running','done')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_token uuid,
    lease_until timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (pilot_id, domain),
    UNIQUE (pilot_id, ordinal),
    FOREIGN KEY (pilot_id, owner_id) REFERENCES public.pharmaleads_site_pilots(id, owner_id)
);
CREATE INDEX pharmaleads_site_pilots_owner_created ON public.pharmaleads_site_pilots(owner_id, created_at);
CREATE INDEX pharmaleads_site_pilot_items_state ON public.pharmaleads_site_pilot_items(pilot_id, state);
ALTER TABLE public.pharmaleads_site_pilots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pharmaleads_site_pilot_items ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.pharmaleads_site_pilots, public.pharmaleads_site_pilot_items
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT ON public.pharmaleads_site_pilots, public.pharmaleads_site_pilot_items
    TO authenticated;
GRANT UPDATE (state, summary, updated_at) ON public.pharmaleads_site_pilots TO authenticated;
GRANT UPDATE (results, state, attempts, lease_token, lease_until, updated_at)
    ON public.pharmaleads_site_pilot_items TO authenticated;
CREATE POLICY pharmaleads_site_pilots_owner ON public.pharmaleads_site_pilots
    FOR ALL TO authenticated
    USING (owner_id = (SELECT auth.uid()) AND owner_id = '677ed1e4-3e73-4f2c-951f-e77386f305da'::uuid)
    WITH CHECK (owner_id = (SELECT auth.uid()) AND owner_id = '677ed1e4-3e73-4f2c-951f-e77386f305da'::uuid);
CREATE POLICY pharmaleads_site_pilot_items_owner ON public.pharmaleads_site_pilot_items
    FOR ALL TO authenticated
    USING (owner_id = (SELECT auth.uid()) AND owner_id = '677ed1e4-3e73-4f2c-951f-e77386f305da'::uuid)
    WITH CHECK (owner_id = (SELECT auth.uid()) AND owner_id = '677ed1e4-3e73-4f2c-951f-e77386f305da'::uuid);
