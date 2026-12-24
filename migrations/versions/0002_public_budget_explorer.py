"""Public budget explorer: budgets, their lines, and questions about them."""

from alembic import op

revision = "public_budget_explorer_01"
down_revision = "0001"

TABLES = ("budgets", "lines", "questions")


def upgrade() -> None:
    op.execute("""
    CREATE TABLE public_budget_explorer_budgets (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        name text NOT NULL,
        currency text NOT NULL,
        status text NOT NULL DEFAULT 'reading' CHECK (status IN ('reading', 'ready', 'failed')),
        source text,
        error text,
        line_count int NOT NULL DEFAULT 0,
        rejected jsonb NOT NULL DEFAULT '[]',
        rejected_count int NOT NULL DEFAULT 0,
        notes text[] NOT NULL DEFAULT '{}',
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CHECK ((status = 'reading') = (source IS NOT NULL))
    );
    CREATE INDEX ON public_budget_explorer_budgets (org_id, id DESC);

    -- Amounts are hundredths of the budget's currency. A blank stays NULL, because missing is not zero.
    CREATE TABLE public_budget_explorer_lines (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        budget_id uuid NOT NULL REFERENCES public_budget_explorer_budgets ON DELETE CASCADE,
        source_row int NOT NULL,
        fiscal_year int NOT NULL,
        department text NOT NULL,
        program text NOT NULL,
        category text NOT NULL,
        kind text NOT NULL CHECK (kind IN ('expense', 'revenue')),
        budgeted bigint,
        actual bigint
    );
    CREATE INDEX ON public_budget_explorer_lines (org_id, budget_id, id);
    CREATE INDEX ON public_budget_explorer_lines (budget_id, fiscal_year, department);

    CREATE TABLE public_budget_explorer_questions (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        budget_id uuid NOT NULL REFERENCES public_budget_explorer_budgets ON DELETE CASCADE,
        question text NOT NULL,
        method text NOT NULL CHECK (method IN ('rules', 'ai')),
        status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed')),
        query jsonb,
        assumptions text[] NOT NULL DEFAULT '{}',
        refusal text,
        asked_by text NOT NULL,
        asked_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON public_budget_explorer_questions (org_id, budget_id, id DESC);
    CREATE INDEX ON public_budget_explorer_questions (budget_id);
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE public_budget_explorer_{table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON public_budget_explorer_{table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE public_budget_explorer_questions, public_budget_explorer_lines, public_budget_explorer_budgets
    """)
