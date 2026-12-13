package auth

import (
	"context"
	"errors"
	"fmt"
	"strings"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/challenge"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

func (s *Service) Register(ctx context.Context, input challenge.Proof, password, displayName string) (domain.User, error) {
	if !s.registrationEnabled {
		return domain.User{}, domain.ErrForbidden
	}
	if len(password) < 12 || len(password) > 256 || len(displayName) > 200 {
		return domain.User{}, domain.ErrInvalid
	}
	var user domain.User
	err := s.withEmailProof(ctx, input, "register", func(q *db.Queries, proof domain.EmailChallenge) error {
		hash, err := credential.HashPassword(password)
		if err != nil {
			return err
		}
		existing, err := q.UserByEmail(ctx, proof.Email)
		if err == nil && existing.UserID != "" {
			return domain.ErrConflict
		}
		if err != nil && !errors.Is(err, pgx.ErrNoRows) {
			return err
		}
		user = domain.User{ID: "user_" + credential.RandomID()[:24], Email: proof.Email, Name: strings.TrimSpace(displayName), Active: true}
		err = q.RegisterUser(ctx, db.RegisterUserParams{UserID: user.ID, Email: user.Email, DisplayName: user.Name, PasswordHash: hash})
		var pgErr *pgconn.PgError
		if errors.As(err, &pgErr) && pgErr.Code == "23505" && pgErr.ConstraintName == "users_email_key" {
			return fmt.Errorf("register user: %w: %w", domain.ErrConflict, err)
		}
		return err
	})
	if err != nil {
		return domain.User{}, err
	}
	return user, nil
}
