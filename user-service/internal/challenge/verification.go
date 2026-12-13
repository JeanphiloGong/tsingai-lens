package challenge

import (
	"context"
	"crypto/hmac"
	"errors"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/ratelimit"
	"github.com/jackc/pgx/v5"
)

// Proof contains the submitted values. The use case supplies the expected purpose.
type Proof struct {
	ID       string
	Email    string
	Code     string
	ClientIP string
}

// Verify takes a normalized address, locks the proof and records failed attempts. The caller commits
// ErrChallenge counters but rolls back database errors and incomplete account writes.
func (s *Service) Verify(ctx context.Context, q *db.Queries, input Proof, purpose string) (domain.EmailChallenge, error) {
	var proof domain.EmailChallenge
	email := input.Email
	if err := ratelimit.VerifyCode(ctx, q, email, input.ClientIP); err != nil {
		return proof, err
	}
	if err := q.LockEmail(ctx, email); err != nil {
		return proof, err
	}
	row, err := q.ChallengeByEmail(ctx, db.ChallengeByEmailParams{Email: email, Purpose: purpose})
	if errors.Is(err, pgx.ErrNoRows) {
		return proof, domain.ErrChallenge
	}
	if err != nil {
		return proof, err
	}
	proof = domain.EmailChallenge{ID: row.ChallengeID, Email: row.Email, Purpose: row.Purpose,
		State: row.State, ExpiresAt: row.ExpiresAt.Time, Attempts: row.Attempts}
	if err = proof.Check(input.ID, email, purpose, time.Now()); err != nil {
		return domain.EmailChallenge{}, err
	}
	if !hmac.Equal(row.CodeDigest, s.challengeCodeDigest(input.ID, email, purpose, input.Code)) {
		if err = q.WrongAttempt(ctx, row.ChallengeID); err != nil {
			return domain.EmailChallenge{}, err
		}
		return domain.EmailChallenge{}, domain.ErrChallenge
	}
	return proof, nil
}
