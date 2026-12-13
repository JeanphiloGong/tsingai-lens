package auth_test

import (
	"errors"
	"testing"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/auth"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/challenge"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testdb"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testutil"
)

func TestResetAfterDeactivation(t *testing.T) {
	ctx := t.Context()
	pool := testdb.Pool(t)
	mailbox := testutil.NewMailbox(t)
	s := auth.New(pool, emailConfig(mailbox))
	const email = "inactive@example.test"
	if _, err := pool.Exec(ctx, `INSERT INTO users (user_id,email,password_hash,email_verified_at)
		VALUES ('inactive',$1,'unchanged',now())`, email); err != nil {
		t.Fatal(err)
	}
	id, err := s.IssueEmailChallenge(ctx, email, "password_reset", "local")
	if err != nil {
		t.Fatal(err)
	}
	proof := challenge.Proof{ID: id, Email: email, Code: mailbox.CodeFor(t, email), ClientIP: "local"}
	if _, err = pool.Exec(ctx, `UPDATE users SET active=false WHERE email=$1`, email); err != nil {
		t.Fatal(err)
	}
	if err = s.ResetPassword(ctx, proof, "replacement-password"); !errors.Is(err, domain.ErrChallenge) {
		t.Fatal("expected proof rejection", err)
	}
	var unchanged bool
	var used int
	err = pool.QueryRow(ctx, `SELECT u.password_hash='unchanged' AND c.state='sent', r.used
		FROM users u JOIN email_challenges c USING(email)
		JOIN auth_rate_limits r ON r.key='verify-email:' || u.email WHERE c.challenge_id=$1`, id).Scan(&unchanged, &used)
	if err != nil || !unchanged || used != 1 {
		t.Fatal("rejected recovery must only charge the verification window", unchanged, used, err)
	}
}
