package auth

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/challenge"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/jackc/pgx/v5"
)

func (s *Service) ResetPassword(ctx context.Context, input challenge.Proof, password string) error {
	if !s.registrationEnabled {
		return domain.ErrForbidden
	}
	if len(password) < 12 || len(password) > 256 {
		return domain.ErrInvalid
	}
	return s.withEmailProof(ctx, input, "password_reset", func(q *db.Queries, proof domain.EmailChallenge) error {
		hash, err := credential.HashPassword(password)
		if err != nil {
			return err
		}
		account, err := q.UserByEmail(ctx, proof.Email)
		if errors.Is(err, pgx.ErrNoRows) {
			return domain.ErrChallenge
		}
		if err != nil {
			return err
		}
		if !account.Active || !account.EmailVerifiedAt.Valid {
			return domain.ErrChallenge
		}
		if err = q.SetPassword(ctx, db.SetPasswordParams{UserID: account.UserID, PasswordHash: hash}); err != nil {
			return err
		}
		return q.RevokeUser(ctx, account.UserID)
	})
}
