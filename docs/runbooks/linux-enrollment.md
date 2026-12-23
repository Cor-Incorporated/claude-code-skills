# Linux端末の登録資格を1台ずつ渡す

本レシピの対象は Cor. の承認済み5台のみ。専用サービス資格の発行、端末内の新規 `/var/lib/cloudflare-warp/mdm.xml` への供給、有効化と無効化を扱う。ポリシーの編集、端末の導入、業務権限の追加、既存の資格の変更は行わない。共通ツールの審査・配布前は架空値検査と dry-run に限る。採用後は標準配布で scripts/lib/linux_enrollment_session.py と scripts/lib/linux_enrollment_receiver.py も同じ版で配置し、入口・レシピ・補助ファイルの照合が揃うまで実行しない。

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

## 初回の応答がない端末を管理者が隔離保全する場合

**配布前の審査候補。復旧と次機移行はいずれも既定で無効。** 実装とレシピの2組の固定値は空のまま提出する。以下の採用・配布はそれぞれ既定の正式審査とCIを通す。承認原本や証跡、識別情報を公開差分へ入れない。手元で固定値を書き換えない。

|判定点|正規の採用条件|
|---|---|
|復旧|本人の機別方針承認と別の会社審査を突合し、非公開の承認文書のSHA-256を `RECOVERY_APPROVAL` と `recovery_approval_sha256` に固定する。後続を1回のみ許可する。|
|次機|後続の実測原本と監査記録を独立照合し、受入れた後続証跡のダイジェストを `RECOVERY_ACCEPTANCE` と `recovery_acceptance_sha256` に固定する。初回は未受入のまま。復旧の再実行は禁止。|

### 初回の判定

**初回資格の全期間を立証できない案件では本方式を採用できない。** 隔離の方針承認は未使用の証明にならない。未知のまま保全できるのは旧設定の由来。許可されたログインだけのエクスポートで対象が0件でも、拒否や有効化・更新の記録が欠けた場合は停止する。既知の作成イベントを再現できない監査フィルターは採用しない。証拠不足を真偽値やゼロ件で補わず、審査担当が欠測区間と理由を別の事故記録に残す。承認文書を生成せず、保全処理・発行・次機を止める。

元の10件は変更しない。claim、issued、未受入・無効・解除済みのclosed、before・profile・arm・detachedの4要求とarm以外の3応答を機別に突合する。有効化記録、追加応答、履歴欠損、他機の先行試行があれば停止する。armの無応答を時間切れと断定しない。

審査する非公開文書は `issuer-run/approval-<node>.json` と `history-<node>.json` の原本各1件。所有者限定0600、通常ファイル、単一リンク。後者は履歴を審査した証拠で、進行可否を示す別台帳には使えない。

- 承認文書は decision（`preserve-unknown-mdm-after-verified-nonuse-once`）、cause（`unanswered-arm-unresolved`）、別々の owner_reference と review_reference、node、対象から始まる5台の order、target_sha256、first_sha256、prior_id、metadata、valid_from、valid_until、history を持つ。時刻は整数のUnix秒で復旧の許可期間を指定し、新しい資格の15分を期間内に収める。
- first_sha256 は初回10件を名前順に並べ、各名称のUTF-8、NUL、本文のSHA-256生32バイトを順に連結した列のSHA-256。metadata は管理者が排他下で対象を確定した際の親デバイス・親inode・ファイルinode・サイズ・mtime_ns・ctime_nsの整数タプルをPythonの repr でUTF-8化したSHA-256。初回の内容や帰属を証明する値ではない。
- history は旧資格の id、作成時刻 start、審査対象の区間終端 end（valid_from と一致）、coverage（`full-token-lifecycle`）、activations・uses・renewals・denials・failures 各0、counts_reconciled が真、collected_at（収集終了の整数Unix秒で valid_from 以上かつ照合時点以下）、履歴文書の evidence_sha256。履歴文書は account、node、first_sha256、審査元の source_sha256、interval（historyからevidence_sha256を除く）を含む。独立した審査で原証の対象・網羅性とダイジェストを確認する。プログラムが原証提供者の署名を検証するわけではない。
- [認証履歴の表示範囲](https://developers.cloudflare.com/cloudflare-one/insights/logs/dashboard-logs/access-authentication-logs/)に注意する。一部アプリでの該当なし、現在無効、最終利用欄の空白のみでは不十分。管理者が有効化・利用・更新の履歴を旧資格の全期間で判定できなければ未承認のまま止める。[資格の読取仕様](https://developers.cloudflare.com/api/zero-trust/access/service-tokens/methods/get/)の last_seen_at が省略される場合もこの候補は停止する。nullだけで不使用を確定しない。

### 審査資料の取得と照合

登録担当が承認済み配布記録にある端末台帳の親を PLAN に指定する。台帳の directory と絶対パス、repo と CONSUMER_REPO、hosts の対象キーと DEVICE を照合する。管理端末の所有者限定領域で、初回原本保全後に次の集計を行う。結果は非公開の審査内だけで使う。原本とハッシュを両方照合し、ハッシュ単独で採否を決めない。

```sh
python3 -I -B - "$PLAN" "$DEVICE" "$CONSUMER_REPO" <<'PY'
import hashlib, json, pathlib, re, sys
root, node, repo = sys.argv[1:]
p = pathlib.Path(root)
if not re.fullmatch(r"[a-z0-9-]+", node) or str(p.resolve(strict=True)) != root:
    raise SystemExit(1)
def read(f):
    if f.resolve(strict=True) != f or not f.is_file() or f.stat().st_nlink != 1:
        raise SystemExit(1)
    return f.read_bytes()
raw = read(p / "enrollment6-review-target.json")
t = json.loads(raw)
if t["directory"] != root or t["repo"] != repo or node not in t["hosts"]:
    raise SystemExit(1)
files = sorted((p / "issuer-run").glob(node + ".*"))
if len(files) != 10:
    raise SystemExit(1)
h = hashlib.sha256()
for f in files:
    h.update(f.name.encode() + b"\0" + hashlib.sha256(read(f)).digest())
print("target_sha256", hashlib.sha256(raw).hexdigest())
print("first_sha256", h.hexdigest())
print("history.start", json.dumps(json.loads(read(p / "issuer-run" / (node + ".issued")))["created"], allow_nan=False))
PY
```

history.start は発行記録の数値と型を小数部まで保持し、画面の表示時刻から再構成しない。画面と出力の母集団や件数の差を原証で説明できない場合、または拒否・失敗を含む全期間の記録を取得できない場合は停止する。空欄を0で補わない。

対象機の保全担当は、対象と操作権限を確定した正式な管理コンソールで排他を確保してから次を実施する。以下は既存の管理権限で実施できる場合に限定し、権限不足なら停止する。旧ファイルの本文は開かない。出力は非公開の metadata のみ。

```sh
/usr/bin/sudo -n /usr/bin/python3 -I -B - <<'PY'
import hashlib, os, pathlib, stat
p = pathlib.Path("/var/lib/cloudflare-warp")
a = p.lstat()
if p.resolve(strict=True) != p or not stat.S_ISDIR(a.st_mode) or a.st_uid or a.st_gid or stat.S_IMODE(a.st_mode) != 0o700:
    raise SystemExit(1)
b = (p / "mdm.xml").lstat()
if (os.listdir(p) != ["mdm.xml"] or b.st_uid or b.st_gid or b.st_nlink != 1
        or not stat.S_ISREG(b.st_mode) or stat.S_IMODE(b.st_mode) != 0o600
        or not a.st_dev == b.st_dev == p.parent.lstat().st_dev):
    raise SystemExit(1)
print("metadata", hashlib.sha256(repr((a.st_dev,a.st_ino,b.st_ino,b.st_size,b.st_mtime_ns,b.st_ctime_ns)).encode()).hexdigest())
PY
```

監督が初回の管理IDと作成時刻を起点に、全用途の成功・拒否と管理側の作成・有効化・更新・失効を許可開始時刻まで突合する。原証の範囲、欠測、取得元と各原本のダイジェストを含む非公開の審査資料を固定し、そのファイルの SHA-256 を source_sha256 に使う。別の審査者が原本と照合し網羅性を確認した場合だけ、上記のスキーマで履歴文書を先に作る。原文を `shasum -a 256` で集計したものを evidence_sha256 に転記し、方針承認と独立審査を別々に参照する承認文書を最後に固定する。両文書は所有者限定で新規作成し、上書きしない。許可期間の残りが15分未満なら発行しない。

予約と監査台帳は同じOS利用者が書ける。双方の消失や同時改変をプログラム単独では検出できない。監督が別管理の保全先で初回・予約・後続の各原証と台帳の対応を保持し、次機まで毎回照合する。管理担当は旧資格の無効維持を継続確認し、履歴断絶・再有効化・不一致時は即停止とする。

採用審査には Linux 上で `bash tests/test-linux-enrollment.sh` の成功、非上書きの検査と `isolation=linux-noreplace` の確認が必要。受信 main の OS・サービス・TPM・パッケージは架空入力で、実機検収とは区別する。対象領域の非上書き対応が不明なら実操作に進まない。

### 採用後の処理順

同じ審査済み入口で対象機に限り `action=recover` を使う。復旧のdry-runは禁止。本人・会社・権限、固定したSSH経路、旧資格の無効、実機の読取専用 inspect を先に確認する。承認と残り時間の再照合後、専用ディレクトリ作成で1回を消費し、予約を監査に記録する。ここからは本人確認の再照合や監督応答の失敗でも消費済みになる。保全に失敗した場合も再送しない。

1. 旧資格の管理ID、版、無効、期限経過を照合する。実機上で未導入・旧経路、管理側で登録許可0・登録増分0・想定外0を確認する。recovery-before は before の new_mdm を除き、incident（custody の内容）、operator_ready、prior_unused_confirmed、uninstalled、exclusive_custody、registration_delta、unexpected を要求する。監督者が専有保全・継続的な履歴確認・実行時承認に対応できる時だけ進める。
2. 旧MDMは未知の保全対象。本文を開かず、親0700・対象0600、root専用、単一通常ファイル、メタデータ一致を確認する。[RENAME_NOREPLACE](https://man7.org/linux/man-pages/man2/rename.2.html) でディレクトリ全体を同じ親直下の `cloudflare-warp-quarantine-1` に1回だけ隔離する。既存物、機能未対応、専有不能、結果不明は停止。保全の記録と監査を確認するまで発行不可。保管期間・処分は別決裁。障害時も旧MDMを削除、転用、交換、復元しない。
3. 旧資格は変更しない。別名・別ID・無効開始の新資格だけを使う。profile で未関連付けの許可準備を unlinked_policy_ready として確認し、新規ディレクトリに限定供給。arm で prior_unused_confirmed、issued_unused_confirmed、今回の専用資格1件だけの関連付けを確認する。新MDMだけを読戻し、保全側はメタデータのみ照合する。予約・保全・発行の各監査が1件ずつあることを待機後と有効化直前に再照合し、欠落と重複は拒否する。実行中の無効化はこの照合に依存させない。
4. registration と after には host_sha256（台帳の対象ホスト配列を fingerprint で計算）、host_device_sha256 と cloud_device_sha256（各面で観測した同一種別の正規端末IDを同じ方法で計算）を追加する。fingerprint は Python の json.dumps に sort_keys=True、allow_nan=False を指定してUTF-8化したSHA-256。管理画面と端末を独立に照合する。TPM拘束、既存経路、プロファイル、前後の同一性を確認する。
5. 常に新資格の無効化、許可の解除と読戻しを優先する。新規の発行記録を特定できる未閉鎖時のみ `action=recover-close` で閉鎖できる。承認期限後や初回記録・承認文書・履歴文書の欠損時も閉鎖だけを扱う。固定された承認ダイジェスト、対象台帳、端末、初回の集計、旧IDと旧クライアントのダイジェストを予約に含め、新規の claim・issued と一体で発行監査に照合する。予約・発行監査各1件、閉鎖監査なし、本人と会社、新規資格の帰属を満たす場合に限り当該IDの読取と無効化を許可する。成功へ昇格させない。未帰属・通信断・異常時は管理者が新設分だけの停止を確認し、再発行せず再審査する。

### 残る端末の条件

監査の予約・隔離・発行・閉鎖各1件と全6段階の要求応答、保全、端末、初回への対応を検証する。successful は全ファイルのダイジェストと先行証跡、対象台帳、機名を結合する。初回の後続は18ファイル、以後各16ファイル。実測に合致する `enrollment-proof-` の監査記録が各1件必要。監査の欠落・重複、閉鎖専用、成功記録だけの持込みは拒否する。

次機は採用した順に通常の `action=enroll` で1台ずつ。before に previous_sha256 と predecessors_healthy、arm に issued_unused_confirmed、registration と after に上記3項目を追加する。先行証跡、機別の予約、資格無効の実状態、端末重複なし、旧経路正常を照合する。欠落、不一致、再失敗で次を止める。業務許可と通信切替は対象外。
