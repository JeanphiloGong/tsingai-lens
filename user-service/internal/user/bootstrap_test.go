package user

import (
	"context"
	"errors"
	"sync"
	"testing"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testdb"
)

func TestBootstrapRules(t *testing.T) {
	ctx := context.Background()
	pool := testdb.Pool(t)
	account := New(pool)
	for _, input := range []struct{ email, password string }{
		{"owner@example.test", "short"},
		{"not-an-email", "tutorial-only-password"},
	} {
		if err := account.Bootstrap(ctx, input.email, input.password); !errors.Is(err, domain.ErrInvalid) {
			t.Fatalf("invalid bootstrap: %v", err)
		}
	}
	var count int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM users").Scan(&count); err != nil || count != 0 {
		t.Fatal("invalid bootstrap wrote an account", count, err)
	}
	start := make(chan struct{})
	results := make(chan error, 2)
	var workers sync.WaitGroup
	for _, email := range []string{"first@example.test", "second@example.test"} {
		workers.Add(1)
		go func() {
			defer workers.Done()
			<-start
			results <- account.Bootstrap(ctx, email, "tutorial-only-password")
		}()
	}
	close(start)
	workers.Wait()
	close(results)
	succeeded, conflicted := 0, 0
	for err := range results {
		switch {
		case err == nil:
			succeeded++
		case errors.Is(err, domain.ErrConflict):
			conflicted++
		default:
			t.Fatalf("concurrent bootstrap: %v", err)
		}
	}
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM users").Scan(&count); err != nil || count != 1 || succeeded != 1 || conflicted != 1 {
		t.Fatal("bootstrap must create exactly one initial account", count, succeeded, conflicted, err)
	}
}
