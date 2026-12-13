package auth_test

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"testing"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/app"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/auth"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/challenge"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/mail"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/ratelimit"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testdb"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testutil"
)

func emailConfig(mailbox *testutil.Mailbox) auth.Config {
	return auth.Config{
		RegistrationEnabled: true,
		ChallengeSecret:     "local-test-secret-at-least-32-bytes",
		SMTP:                mail.SMTPSettings{Address: mailbox.Address, From: "Lens <noreply@example.test>", TLSMode: "none"},
	}
}

func TestRegistration(t *testing.T) {
	ctx := context.Background()
	pool := testdb.Pool(t)
	mailbox := testutil.NewMailbox(t)
	s := app.New(pool, emailConfig(mailbox))
	codeFor := func(email string) string { return mailbox.CodeFor(t, email) }
	var err error
	issue := func(email, purpose string) (string, string) {
		challengeID, err := s.Auth.IssueEmailChallenge(ctx, email, purpose, "service-test")
		if err != nil {
			t.Fatal(err)
		}
		return challengeID, codeFor(email)
	}
	password := "tutorial-only-password"
	email := fmt.Sprintf("registration-%d@example.test", time.Now().UnixNano())
	challengeID, verificationCode := issue(email, "register")
	_, err = s.Auth.IssueEmailChallenge(ctx, email, "register", "service-test")
	var limited *ratelimit.Limited
	if !errors.As(err, &limited) {
		t.Fatal("cooldown did not reject", err)
	}
	var success int
	var mutex sync.Mutex
	var wg sync.WaitGroup
	for range 2 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			_, err := s.Auth.Register(ctx, challenge.Proof{ID: challengeID, Email: email, Code: verificationCode, ClientIP: "service-test"}, password, "Researcher")
			mutex.Lock()
			defer mutex.Unlock()
			if err == nil {
				success++
			} else if !errors.Is(err, domain.ErrChallenge) {
				t.Error(err)
			}
		}()
	}
	wg.Wait()
	if success != 1 {
		t.Fatal("concurrent proof use", success)
	}
	user, sessionToken, err := s.Auth.LoginWithPassword(ctx, email, password, "test-client")
	if err != nil {
		t.Fatal(err)
	}
	perms, err := s.Access.Permissions(ctx, user.ID)
	if err != nil || len(perms) != 0 {
		t.Fatal("registration granted privileges", perms, err)
	}
	resetID, resetCode := issue(email, "password_reset")
	if err = s.Auth.ResetPassword(ctx, challenge.Proof{ID: challengeID, Email: email, Code: verificationCode, ClientIP: "service-test"}, "new-tutorial-password"); err != domain.ErrChallenge {
		t.Fatal("purpose reuse", err)
	}
	if err = s.Auth.ResetPassword(ctx, challenge.Proof{ID: resetID, Email: email, Code: resetCode, ClientIP: "service-test"}, "new-tutorial-password"); err != nil {
		t.Fatal(err)
	}
	if _, err = s.Sessions.Resolve(ctx, sessionToken); err != domain.ErrUnauthenticated {
		t.Fatal("old session survived", err)
	}
	if _, _, err = s.Auth.LoginWithPassword(ctx, email, password, "test-client"); err != domain.ErrUnauthenticated {
		t.Fatal("old password survived", err)
	}
	if _, _, err = s.Auth.LoginWithPassword(ctx, email, "new-tutorial-password", "test-client"); err != nil {
		t.Fatal(err)
	}
	wrongEmail := fmt.Sprintf("wrong-%d@example.test", time.Now().UnixNano())
	wrongChallengeID, wrongChallengeCode := issue(wrongEmail, "register")
	wrong := "000000"
	if wrong == wrongChallengeCode {
		wrong = "111111"
	}
	for range 5 {
		if _, err = s.Auth.Register(ctx, challenge.Proof{ID: wrongChallengeID, Email: wrongEmail, Code: wrong, ClientIP: "service-test"}, password, ""); err != domain.ErrChallenge {
			t.Fatal(err)
		}
	}
	var attempts int
	if err = pool.QueryRow(ctx, "SELECT attempts FROM email_challenges WHERE challenge_id=$1", wrongChallengeID).Scan(&attempts); err != nil || attempts != 5 {
		t.Fatal("wrong attempts rolled back", attempts, err)
	}
	if _, err = s.Auth.Register(ctx, challenge.Proof{ID: wrongChallengeID, Email: wrongEmail, Code: wrongChallengeCode, ClientIP: "service-test"}, password, ""); err != domain.ErrChallenge {
		t.Fatal("exhausted proof accepted", err)
	}
	if _, err = pool.Exec(ctx, "UPDATE auth_rate_limits SET reset_at=now()-interval '1 second' WHERE key=$1", "cooldown:register:"+wrongEmail); err != nil {
		t.Fatal(err)
	}
	newer, newCode := issue(wrongEmail, "register")
	if newer == wrongChallengeID {
		t.Fatal("challenge not replaced")
	}
	if _, err = s.Auth.Register(ctx, challenge.Proof{ID: wrongChallengeID, Email: wrongEmail, Code: wrongChallengeCode, ClientIP: "service-test"}, password, ""); err != domain.ErrChallenge {
		t.Fatal("old challenge resurrected", err)
	}
	if _, err = pool.Exec(ctx, "UPDATE email_challenges SET expires_at=now() WHERE challenge_id=$1", newer); err != nil {
		t.Fatal(err)
	}
	if _, err = s.Auth.Register(ctx, challenge.Proof{ID: newer, Email: wrongEmail, Code: newCode, ClientIP: "service-test"}, password, ""); err != domain.ErrChallenge {
		t.Fatal("expired proof accepted", err)
	}
	// Old/operator accounts have no verified_at and cannot be recovered by email.
	if _, err = pool.Exec(ctx, "INSERT INTO users(user_id,email,password_hash) VALUES('legacy','legacy@example.test','!')"); err != nil {
		t.Fatal(err)
	}
	opaque, err := s.Auth.IssueEmailChallenge(ctx, "legacy@example.test", "password_reset", "service-test")
	if err != nil {
		t.Fatal(err)
	}
	if err = s.Auth.ResetPassword(ctx, challenge.Proof{ID: opaque, Email: "legacy@example.test", Code: "123456", ClientIP: "service-test"}, password); err != domain.ErrChallenge {
		t.Fatal("unverified recovery", err)
	}
	// Actual SMTP rejection must leave a failed challenge and never an account.
	mailbox.Reject.Store(true)
	_, err = s.Auth.IssueEmailChallenge(ctx, "failed@example.test", "register", "service-test")
	if err == nil {
		t.Fatal("SMTP rejection ignored")
	}
	var state string
	if err = pool.QueryRow(ctx, "SELECT state FROM email_challenges WHERE email='failed@example.test'").Scan(&state); err != nil || state != "failed" {
		t.Fatal("failure state", state, err)
	}
	// A fresh service instance shares durable counters.
	reloaded := app.New(pool, emailConfig(mailbox))
	if _, err = reloaded.Auth.IssueEmailChallenge(ctx, "failed@example.test", "register", "service-test"); !errors.As(err, &limited) {
		t.Fatal("restart bypassed cooldown", err)
	}
}

func TestEmailChallengeTransactionRollback(t *testing.T) {
	ctx := context.Background()
	pool := testdb.Pool(t)
	mailbox := testutil.NewMailbox(t)
	identity := app.New(pool, emailConfig(mailbox))
	email, password := "atomic@example.test", "tutorial-only-password"
	challengeID, err := identity.Auth.IssueEmailChallenge(ctx, email, "register", "atomic-test")
	if err != nil {
		t.Fatal(err)
	}
	code := mailbox.CodeFor(t, email)
	_, err = pool.Exec(ctx, `CREATE FUNCTION reject_challenge_consumption() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.state='consumed' THEN RAISE EXCEPTION 'synthetic consume failure'; END IF; RETURN NEW; END $$;
CREATE TRIGGER reject_challenge_consumption BEFORE UPDATE ON email_challenges FOR EACH ROW EXECUTE FUNCTION reject_challenge_consumption();`)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if _, err := pool.Exec(ctx, `DROP TRIGGER IF EXISTS reject_challenge_consumption ON email_challenges;DROP FUNCTION IF EXISTS reject_challenge_consumption()`); err != nil {
			t.Error(err)
		}
	})
	if _, err = identity.Auth.Register(ctx, challenge.Proof{ID: challengeID, Email: email, Code: code, ClientIP: "atomic-test"}, password, ""); err == nil {
		t.Fatal("registration ignored failed proof consumption")
	}
	var count int
	var state string
	if err = pool.QueryRow(ctx, "SELECT count(*) FROM users").Scan(&count); err != nil || count != 0 {
		t.Fatal("partial registration persisted", count, err)
	}
	if err = pool.QueryRow(ctx, "SELECT state FROM email_challenges WHERE challenge_id=$1", challengeID).Scan(&state); err != nil || state != "sent" {
		t.Fatal(state, err)
	}
	if _, err = pool.Exec(ctx, "ALTER TABLE email_challenges DISABLE TRIGGER reject_challenge_consumption"); err != nil {
		t.Fatal(err)
	}
	if _, err = identity.Auth.Register(ctx, challenge.Proof{ID: challengeID, Email: email, Code: code, ClientIP: "atomic-test"}, password, ""); err != nil {
		t.Fatal(err)
	}
	_, token, err := identity.Auth.LoginWithPassword(ctx, email, password, "test-client")
	if err != nil {
		t.Fatal(err)
	}
	resetID, err := identity.Auth.IssueEmailChallenge(ctx, email, "password_reset", "atomic-test")
	if err != nil {
		t.Fatal(err)
	}
	resetCode := mailbox.CodeFor(t, email)
	if _, err = pool.Exec(ctx, "ALTER TABLE email_challenges ENABLE TRIGGER reject_challenge_consumption"); err != nil {
		t.Fatal(err)
	}
	if err = identity.Auth.ResetPassword(ctx, challenge.Proof{ID: resetID, Email: email, Code: resetCode, ClientIP: "atomic-test"}, "replacement-password"); err == nil {
		t.Fatal("recovery ignored failed proof consumption")
	}
	if _, err = identity.Sessions.Resolve(ctx, token); err != nil {
		t.Fatal("failed recovery revoked session", err)
	}
	if _, _, err = identity.Auth.LoginWithPassword(ctx, email, password, "test-client"); err != nil {
		t.Fatal("failed recovery changed password", err)
	}
	if err = pool.QueryRow(ctx, "SELECT state FROM email_challenges WHERE challenge_id=$1", resetID).Scan(&state); err != nil || state != "sent" {
		t.Fatal("failed recovery consumed proof", state, err)
	}
}
