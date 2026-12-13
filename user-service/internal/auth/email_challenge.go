package auth

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/challenge"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/store"
)

func (s *Service) IssueEmailChallenge(ctx context.Context, email, purpose, clientIP string) (string, error) {
	if !s.registrationEnabled {
		return "", domain.ErrForbidden
	}
	return s.challenges.IssueEmail(ctx, email, purpose, clientIP)
}

// withEmailProof keeps counters for rejected proofs. apply may return ErrChallenge
// only before writing account data. Other errors roll back the whole transaction.
func (s *Service) withEmailProof(ctx context.Context, input challenge.Proof, purpose string,
	apply func(*db.Queries, domain.EmailChallenge) error) error {
	email, err := challenge.NormalizeEmail(input.Email)
	if err != nil {
		return err
	}
	input.Email = email
	var proofErr error
	err = store.InTx(ctx, s.pool, func(q *db.Queries) error {
		proof, err := s.challenges.Verify(ctx, q, input, purpose)
		if err == nil {
			err = apply(q, proof)
		}
		if errors.Is(err, domain.ErrChallenge) {
			proofErr = err
			return nil
		}
		if err != nil {
			return err
		}
		return q.ConsumeChallenge(ctx, proof.ID)
	})
	if err != nil {
		return err
	}
	return proofErr
}
