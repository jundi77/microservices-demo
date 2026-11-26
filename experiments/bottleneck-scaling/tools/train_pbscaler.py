"""Train PBScaler's SLO-violation predictor (RandomForest) on this cluster's data (plan P3).

Runs INSIDE bottleneck/pbscaler (scikit-learn 1.2.1, the version run_pbscaler.py loads the
model with). Upstream simulation/RandomForestClassify.py is imported for its data_loader and
setup_seed; its __main__ (hard-coded paths) is replaced by this file. Same estimator
(RandomForestClassifier() defaults), same seed 20, same train_test_split defaults.

  python train_pbscaler.py <train.csv> <out_dir>
writes <out_dir>/RandomForestClassify.model and <out_dir>/pbscaler_train_report.json
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.environ.get("PBSCALER_SRC", "/upstream"), "simulation"))
import RandomForestClassify as up  # noqa: E402  (upstream)
import joblib  # noqa: E402
from sklearn.ensemble import RandomForestClassifier  # noqa: E402
from sklearn.metrics import accuracy_score, recall_score, roc_auc_score  # noqa: E402
from sklearn.model_selection import train_test_split  # noqa: E402

csv_path, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
up.setup_seed(20)
x, y = up.data_loader(csv_path)
X_train, X_test, y_train, y_test = train_test_split(x, y)
model = RandomForestClassifier()
model.fit(X_train, y_train)
pred = model.predict(X_test)
rep = dict(rows=int(len(y)), share_slo_ok=float(y.mean()), test_acc=float(accuracy_score(y_test, pred)),
           recall_violation=float(recall_score(y_test, pred, pos_label=0)),
           auc=float(roc_auc_score(y_test, pred)) if len(set(y_test)) > 1 else None)
joblib.dump(model, os.path.join(out, "RandomForestClassify.model"))
json.dump(rep, open(os.path.join(out, "pbscaler_train_report.json"), "w"), indent=1)
print(json.dumps(rep))
