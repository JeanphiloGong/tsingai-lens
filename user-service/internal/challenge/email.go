package challenge

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"math/big"
	"net/mail"
	"strings"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/ratelimit"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/store"
	"github.com/jackc/pgx/v5"
)

// NormalizeEmail validates the bare address before opening a transaction.
func NormalizeEmail(email string) (string, error) {
	email = strings.ToLower(strings.TrimSpace(email))
	parsed, err := mail.ParseAddress(email)
	if err != nil || parsed.Address != email || len(email) > 254 {
		return "", domain.ErrInvalid
	}

	return email, nil
}

func (s *Service) IssueEmail(ctx context.Context, email, purpose, clientIP string) (string, error) {
	email, err := NormalizeEmail(email)
	if err != nil {
		return "", err
	}

	if purpose != "register" && purpose != "password_reset" {
		return "", domain.ErrInvalid
	}

	challengeID := credential.RandomID()

	number, err := rand.Int(rand.Reader, big.NewInt(1000000))
	if err != nil {
		return "", err
	}

	verificationCode := fmt.Sprintf("%06d", number.Int64())

	eligible := false

	err = store.InTx(ctx, s.pool, func(queries *db.Queries) error {
		if err := ratelimit.SendCode(ctx, queries, email, purpose, clientIP); err != nil {
			return err
		}
		if err := queries.LockEmail(ctx, email); err != nil {
			return err
		}

		if purpose == "register" {
			_, err := queries.UserByEmail(ctx, email)
			if err != nil && !errors.Is(err, pgx.ErrNoRows) {
				return err
			}

			eligible = errors.Is(err, pgx.ErrNoRows)
		} else {
			var err error

			eligible, err = queries.CanResetEmail(ctx, email)
			if err != nil {
				return err
			}
		}
		if !eligible {
			return nil
		}
		return queries.PutChallenge(
			ctx,
			db.PutChallengeParams{
				ChallengeID: challengeID,
				Email:       email,
				Purpose:     purpose,
				CodeDigest:  s.challengeCodeDigest(challengeID, email, purpose, verificationCode),
			},
		)
	})
	if err != nil {
		return "", err
	}

	if !eligible {
		return challengeID, nil
	}
	if err = s.smtp.Send(ctx, email, purpose, verificationCode); err != nil {
		markCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 2*time.Second)
		defer cancel()

		_ = db.New(s.pool).MarkFailed(markCtx, challengeID)
		return "", err
	}
	affectedRows, err := db.New(s.pool).MarkSent(ctx, challengeID)
	if err != nil {
		return "", err
	}

	if affectedRows != 1 {
		return "", domain.ErrConflict
	}

	return challengeID, nil
}
