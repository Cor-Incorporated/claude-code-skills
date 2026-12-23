# Linux端末の登録資格を1台ずつ渡す

本レシピの対象は Cor. の承認済み5台のみ。専用サービス資格の発行、端末内の新規 `/var/lib/cloudflare-warp/mdm.xml` への供給、有効化と無効化を扱う。ポリシーの編集、端末の導入、業務権限の追加、既存の資格の変更は行わない。共通ツールの審査・配布前は架空値検査と dry-run に限る。

## 運用者の順序

1. 既存の会社審査を経た版で、管理Macの専用ディレクトリを `$PLAN` に指定する。端末台帳から生成した本人所有0600の `enrollment6-review-target.json` のダイジェストをレシピ宣言と実装で照合する。管理データはリポジトリに入れない。CLI、Node、依存ロックも固定。テストは `bash tests/test-linux-enrollment.sh`。
2. 承認された台帳から対象を1台ずつ選ぶ。審査済みシェル入口の確認例。

```sh
bash ~/.claude/scripts/register-secret-verified.sh --recipe cloudflare-linux-enrollment CF_LINUX_ENROLLMENT "$CONSUMER_REPO" --repo-dir "$PLAN" --param "node=$DEVICE" --param action=enroll --dry-run
```

3. 本人の発行元委任を会社1社で確認し、既定のCLIや別用途の資格を変更せず専用の名前付きプロファイルを使用する。会社、本人、user:read、account:read、access-service-token.read / write、必要な更新権限のみ。同意画面の許可範囲と実使用範囲を分け、許可範囲の本人承認、現行アカウント一覧が対象1社のみ、全リクエストが当該1社固定の3条件を確認する。会社管理画面の担当が読戻し可能で、対象だけを解除できることが必要。固定の署名済み配布物、オフライン依存、既存の監視・経路、TPM、sudo・SSHの入力記録なし、サービスの起動順、共有設定への影響なしを確認する。旧経路は維持する。
4. 実施時に担当側で `$PLAN/issuer-run` を0700で初回だけ作成。上記の同一コマンドから dry-run 指定だけを外す。本人による秘密値の入力はない。登録処理の同時実行禁止。発行前の重複確認に限り公式CLIの `list --name … --quiet` を使い、ページ情報の表示を止める。終了0・標準エラーなし・空のJSON配列が揃わない場合は発行しない。端末別の claim を排他作成し、応答不明時は再送しない。登録用資格は役割を分け、他のアプリに関連付けない。15分・無効で新規作成し、作成版、期限、名前、ID、Client IDを共通CLIの独立GETと照合。版や状態が欠落したら停止。APIが期間を受け入れない場合も延長しない。
5. 登録操作前に、監督が専用プロファイルと登録許可を正規画面で照合する。登録が成功または失敗したら直ちに当該の関連付けだけを除去する。レシピは無効化を先行し、解除の観測を別に待つ。管理画面の扱いは下表のとおり。実登録は会社と端末の双方で同じ端末IDを確認し、TPM拘束と姿勢確認専用を条件とする。

## 監督側の実測受渡し

`issuer-run/<node>.<challenge>.request` ごとに、担当が同じディレクトリに0600で同名の `.observed` を排他作成する。要求の全キーをそのまま含め、observed_at（読戻し時刻のUnix秒、60秒未満）と facts だけを加える。同一ディレクトリ内の所有者専用一時ファイルに書込みを終え、既存ファイルを置換しないアトミックなリネームで公開する。受入値の生成や決め打ちは禁止。管理画面と実機の照合結果のみを使う。同一OS利用者による証跡なので、独立した署名やAPIによる自動照会の証明にはならない。Service Tokenの管理IDだけを用い、Client IDや秘密、応答本文は記入しない。

|段階|監督が実際に照合する facts|待機上限|
|---|---|---|
|before|package_sha256, tpm2, input_logged, old_healthy, no_reload_pending, new_mdm, policy_ids, company_scope_confirmed|180秒|
|profile|登録許可なし。共通項目とpolicy_ids。機別トークンとLinuxのAND、Posture only、モード変更不可|300秒|
|arm|共通項目とaction、include、other_policy_ids、mdm_private。非公開の受領後、単一Service Authに今回の管理IDのみ関連付け|150秒|
|registration|有効化後に導入。共通項目と registration_delta、unexpected、match、hardware_bound、old_healthy|最長180秒かつ資格期限の30秒前まで|
|detached|今回の許可を外し、policy_ids、unexpectedを照合。異常終了時も解除|90秒|
|after|registrationの全項目とpolicy_ids。失効後も同じ端末・プロファイルが有効、旧経路健全|90秒|

共通項目はprofile、mode、os、mode_switch、token_ids。実装の `Session.facts`、`enroll`、`lifecycle` が照合する。権限・対象・業務影響・署名の不明は停止。実測できないものを合格として書き込まない。

## 中断と撤収

- claimだけが残れば発行結果不明。新規発行禁止。正規の会社一覧で今回の名称と作成時刻を照合。無関係な資格に触れない。
- `.issued` があり `.closed` がない場合は、監督が新規関連付けだけを解除してから、同一のシェル入口で `action=close` を指定する。登録要求、資格の再発行、再送、有効化、更新期間の変更は禁止。無効化前に発行記録と時刻、UUID・名前・作成日時・Client IDのハッシュを照合する。版や期間の変更は同じ資格の無効化を妨げず、最終受入を拒否する。本人性の不一致やCLI障害・標準エラー出力時はAPIの無効化を保証できないため、管理画面の担当は登録許可の解除と当該資格の停止確認を直ちに行う。強制終了やCLI障害時に自動停止を保証しない。
- 失敗端末は自動で再開しない。閉鎖だけでは次機の条件を満たさない。新規の専用端末登録、設定ファイル、パッケージの撤収対象を現物と突合し、既存設定の削除を避ける。登録後のmdm.xmlは無効資格を含むため保護を維持。設定削除・再登録は別判断。
- [Linux配布](https://developers.cloudflare.com/cloudflare-one/tutorials/deploy-client-headless-linux/)、[資格管理](https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/)、[更新API](https://developers.cloudflare.com/api/zero-trust/access/service-tokens/methods/update/)、[TPMの前提](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/cloudflare-one-client/deployment/mdm-deployment/hardware-backed-registration/)を参照。
