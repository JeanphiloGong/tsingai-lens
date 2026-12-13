package auth

import (
	"context"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/session"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/store"
)

// ChangePassword verifies the current password, stores a replacement, and revokes old sessions.
func (s *Service) ChangePassword(ctx context.Context, sessionToken, oldPassword, newPassword string) error {
	if len(newPassword) < 12 {
		return domain.ErrInvalid
	}

	return store.InTx(ctx, s.pool, func(queries *db.Queries) error {
		userRow, err := session.LockUser(ctx, queries, sessionToken)
		if err != nil {
			return err
		}
		if !credential.PasswordMatches(oldPassword, userRow.PasswordHash) {
			return domain.ErrUnauthenticated
		}

		encodedPasswordHash, err := credential.HashPassword(newPassword)
		if err != nil {
			return err
		}

		if err = queries.SetPassword(ctx, db.SetPasswordParams{
			UserID:       userRow.UserID,
			PasswordHash: encodedPasswordHash,
		}); err != nil {
			return err
		}

		return queries.RevokeUser(ctx, userRow.UserID)
	})
}
