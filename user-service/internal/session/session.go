package session

import (
	"context"
	"errors"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type Service struct{ pool *pgxpool.Pool }

func New(pool *pgxpool.Pool) *Service { return &Service{pool: pool} }

// Issue creates the session in the caller's transaction. Only return the token after commit.
func Issue(ctx context.Context, q *db.Queries, userID string) (string, error) {
	token := credential.RandomID()
	err := q.AddSession(ctx, db.AddSessionParams{TokenHash: credential.TokenHash(token), UserID: userID})
	if err != nil {
		return "", err
	}
	return token, nil
}

// authenticateSessionRow converts persisted state and delegates validity checks to Session.Authenticate.
func authenticateSessionRow(sessionRow db.SessionByTokenHashRow, now time.Time) (domain.User, error) {
	session := domain.Session{
		User:      domain.User{ID: sessionRow.UserID, Email: sessionRow.Email, Name: sessionRow.DisplayName, Active: sessionRow.Active},
		ExpiresAt: sessionRow.ExpiresAt.Time,
	}
	if sessionRow.RevokedAt.Valid {
		session.RevokedAt = &sessionRow.RevokedAt.Time
	}
	return session.Authenticate(now)
}

func (s *Service) Resolve(ctx context.Context, sessionToken string) (domain.User, error) {
	if sessionToken == "" {
		return domain.User{}, domain.ErrUnauthenticated
	}
	sessionRow, err := db.New(s.pool).SessionByTokenHash(ctx, credential.TokenHash(sessionToken))
	if errors.Is(err, pgx.ErrNoRows) {
		return domain.User{}, domain.ErrUnauthenticated
	}
	if err != nil {
		return domain.User{}, err
	}
	return authenticateSessionRow(sessionRow, time.Now())
}

func (s *Service) Logout(ctx context.Context, sessionToken string) error {
	return db.New(s.pool).Revoke(ctx, credential.TokenHash(sessionToken))
}

// LockUser rechecks the session after waiting for the account lock. The caller
// must keep that lock until its password or administrative change commits.
func LockUser(ctx context.Context, q *db.Queries, token string) (db.User, error) {
	hash := credential.TokenHash(token)
	row, err := q.SessionByTokenHash(ctx, hash)
	if errors.Is(err, pgx.ErrNoRows) {
		return db.User{}, domain.ErrUnauthenticated
	}
	if err != nil {
		return db.User{}, err
	}
	account, err := q.UserByID(ctx, row.UserID)
	if err != nil {
		return db.User{}, err
	}
	row, err = q.SessionByTokenHash(ctx, hash)
	if err != nil {
		return db.User{}, err
	}
	if _, err = authenticateSessionRow(row, time.Now()); err != nil {
		return db.User{}, err
	}
	return account, nil
}
