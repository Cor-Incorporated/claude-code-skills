# 既存の Cloudflare Tunnel を Bitwarden の指定先に一度だけ保管する

対象は未接続で経路のない Tunnel 1件。会社管理者が管理端末で使う。取得するのは[既存のコネクタ用トークン](https://developers.cloudflare.com/api/tunnels/token/methods/get/)だけ。Access の Service Token とオリジンの認証情報は別に扱う。GitHub への登録、再発行、ローテーション、DNS、接続、サービス起動は行わない。

## 審査と事前検査

- `scripts/lib/secret-verify-recipes.json` と `scripts/lib/tunnel_vault.py` の両方が同じ SHA-256 を要求する。対象やツールを変える場合は再レビューする。
- 管理端末に置く `tunnel-vault-target.json` は所有者だけが読み書きする通常ファイル（0600）。保管値やセッションを含めない。アカウント、Tunnel、会社の利用者、組織、コレクション、直接管理者数、リポジトリ、明示プロファイル、ツールの絶対パスと照合用ハッシュを固定する。端末固有のファイルはリポジトリに置かない。
- 例のリポジトリ名とディレクトリは架空。実行時は承認済みの組み合わせだけを使う。`--repo-dir` は照合用ファイルのあるディレクトリを指す。リポジトリ名は対象の照合に使う。

```sh
bash ~/.claude/scripts/register-secret-verified.sh --recipe cloudflare-tunnel-vault TUNNEL_CONNECTOR example/unit --repo-dir /approved/target --dry-run
```

事前検査はローカルの照合だけで終わる。CLI のログイン、取得権限、保管成功、接続可否は別に検収する。レビュー中の差分で本登録を実行しない。

## 本人端末で確認すること

1. [既存のアカウント権限または個別の権限](https://developers.cloudflare.com/tunnel/guides/granular-permissions/)が対象を含むことを確認する。管理画面へのログインと CLI の認証状態は別々に確認する。指定した本人のプロファイルが有効で、対象アカウントと取得に必要なスコープが確認できる場合に限る。新しい担当や権限を作らない。
2. [Tunnel 本体](https://developers.cloudflare.com/api/tunnels/methods/get/)と[設定](https://developers.cloudflare.com/api/tunnels/config/methods/get/)が未接続で、転送先のない状態であることを確認する。経路全体の不在は ingress だけから判断できないため、管理画面でも確認する。
3. [Bitwarden CLI](https://bitwarden.com/help/cli/) はロック済みの会社アカウントで開始する。プロンプトを管理端末で直接操作する。事前にセッションを出力、転記、共有しない。解錠結果は親シェルに返さず、処理中の Bitwarden 子プロセスだけに渡す。
4. 表示された項目名、組織、コレクションを照合する。直接割当だけで全閲覧者は分からない。管理者を含む実効閲覧範囲、本人の編集可否、ゴミ箱を含め同名がないこと、他の作業者による並行登録がないことを確認できた場合に限り、本人が画面上で確定する。保管庫の項目一覧を取得して自動判定する処理はない。

## 処理結果と中断

確認後に取得するのは固定した Tunnel 1件。応答のアカウントと Tunnel ID を照合し、範囲が変わっていないことを再確認してから、コネクタ用の値を標準入力で Bitwarden に渡す。作成応答とその ID の読戻しで、所属先、非表示欄、Tunnel ID が一致し、CLI の再ロックを確認した場合だけ成功とする。この読戻しは CLI の結果に限られ、別端末への同期やコネクタの稼働は保証しない。

- 取得を試みる直前に空の記録ファイルを排他的に作る。同一端末の同じアカウントと Tunnel に対する再実行を止める。別の管理端末との排他は本人が確保する。
- 取得後に検査で停止した場合は値を転記しない。作成応答が不明、または読戻しに失敗した場合は、指定先の作成有無を管理者が照合する。記録ファイルを消して再実行しない。自動の削除や再送もしない。
- 再ロックが確認できない場合は会社端末で `bw lock` を実行する。監査記録には処理段階と判定のみを残し、コマンド出力や例外本文を転記しない。

`bash tests/test-tunnel-vault.sh` は架空の配布元と保管先で正常・拒否・中断を検査する。対象違いを受け付ける変更を加えたコピーで同じテストが失敗することも確かめる。
