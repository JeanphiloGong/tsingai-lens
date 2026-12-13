package access

import (
	"context"
	"encoding/json"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
)

// PreserveAdministratorAndAudit checks the postcondition and saves the event
// using the caller's transaction. It neither starts nor commits a transaction.
func PreserveAdministratorAndAudit(ctx context.Context, queries *db.Queries, actor, kind, target, action string, details map[string]any) error {
	count, err := queries.CountAdmins(ctx)
	if err != nil {
		return err
	}
	if count == 0 {
		return domain.ErrConflict
	}
	encoded, err := json.Marshal(details)
	if err != nil {
		return err
	}
	return queries.Audit(ctx, db.AuditParams{ActorID: actor, TargetType: kind, TargetID: target, Action: action, Details: encoded})
}
