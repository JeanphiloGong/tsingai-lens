package ratelimit

import (
	"context"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
)

type Limited struct{ Seconds int }

var errLimited = &domain.Error{Kind: domain.RateLimit, Code: "rate_limited"}

func (e *Limited) Error() string { return "rate_limited" }
func (e *Limited) Unwrap() error { return errLimited }

type rule struct {
	key              string
	seconds, maximum int32
}

func reserve(ctx context.Context, queries *db.Queries, rules ...rule) error {
	for _, rule := range rules {
		row, err := queries.ReserveRate(ctx, db.ReserveRateParams{Key: rule.key, Seconds: rule.seconds})
		if err != nil {
			return err
		}

		if row.Used > rule.maximum {
			seconds := int(time.Until(row.ResetAt.Time).Seconds()) + 1
			if seconds < 1 {
				seconds = 1
			}

			return &Limited{Seconds: seconds}
		}
	}
	return nil
}
