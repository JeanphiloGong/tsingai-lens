package access

import (
	"context"
	"strings"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/store"
)

func (s *Service) InitializeAdmin(ctx context.Context, email string) error {
	return store.InTx(ctx, s.pool, func(queries *db.Queries) error {
		if err := queries.LockAdministration(ctx); err != nil {
			return err
		}
		count, err := queries.CountAdmins(ctx)
		if err != nil {
			return err
		}
		if count != 0 {
			return domain.ErrConflict
		}
		user, err := queries.UserByEmail(ctx, strings.ToLower(strings.TrimSpace(email)))
		if err != nil {
			return err
		}
		if !user.Active {
			return domain.ErrInvalid
		}
		if err = queries.GrantGroup(ctx, db.GrantGroupParams{UserID: user.UserID, GroupCode: "admin"}); err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, user.UserID, "user", user.UserID, "initialize_admin", map[string]any{})
	})
}
