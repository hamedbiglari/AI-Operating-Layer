"""Record each claim/source evidence link mutation in its knowledge history."""
from alembic import op

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION audit_knowledge_evidence_link() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            link claim_evidence%ROWTYPE;
            topic uuid;
            source_key uuid;
        BEGIN
            IF TG_OP = 'DELETE' THEN link := OLD; ELSE link := NEW; END IF;
            SELECT knowledge_object_id INTO topic FROM claims
              WHERE id = link.claim_id AND organization_id = link.organization_id;
            SELECT source_id INTO source_key FROM evidence
              WHERE id = link.evidence_id AND organization_id = link.organization_id;
            IF topic IS NOT NULL THEN
                INSERT INTO audit_logs (id, organization_id, resource_type, resource_id, action,
                                        old_value, new_value, created_at, updated_at)
                VALUES (gen_random_uuid(), link.organization_id, 'knowledge_object', topic,
                        'evidence_link.' || lower(TG_OP),
                        CASE WHEN TG_OP <> 'INSERT' THEN jsonb_build_object('evidence_id', OLD.evidence_id, 'claim_id', OLD.claim_id, 'relation', OLD.relation) END,
                        jsonb_build_object('source_id', source_key, 'evidence_id', link.evidence_id, 'claim_id', link.claim_id, 'relation', link.relation),
                        clock_timestamp(), clock_timestamp());
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END $$;
    """)
    op.execute("""CREATE TRIGGER knowledge_evidence_change BEFORE INSERT OR UPDATE OR DELETE
                  ON claim_evidence FOR EACH ROW EXECUTE FUNCTION audit_knowledge_evidence_link()""")


def downgrade():
    op.execute("DROP TRIGGER knowledge_evidence_change ON claim_evidence")
    op.execute("DROP FUNCTION audit_knowledge_evidence_link()")
