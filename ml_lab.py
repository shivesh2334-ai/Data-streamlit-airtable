"""Synthetic-only grouped holdout baseline (no clinical predictions or upload)."""
from research_core import ValidationError, is_missing

def run_baseline(study,records,target,features):
    import pandas as pd
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import balanced_accuracy_score, accuracy_score, confusion_matrix
    from sklearn.model_selection import GroupShuffleSplit
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler
    fields={f.key:f for f in study.fields}
    if target not in fields or fields[target].kind!="binary":
        raise ValidationError("Choose a binary target.")
    if not features or target in features or any(k not in fields or fields[k].kind not in ("binary","number","integer","category") for k in features):
        raise ValidationError("Select valid predictors, excluding the target.")
    rows=[r for r in records if r["status"]=="Reviewed" and r.get(target) in (0,1)]
    if len(rows)<30 or len({r["subject_code"] for r in rows})<20:
        raise ValidationError("At least 30 reviewed records and 20 distinct subjects with known target are required.")
    df=pd.DataFrame(rows)
    y=df[target].astype(int)
    if y.nunique()!=2: raise ValidationError("Both target classes are required.")
    x=df[features].copy()
    numeric=[k for k in features if fields[k].kind in ("binary","number","integer")]
    cats=[k for k in features if k not in numeric]
    for k in numeric:
        x[k]=pd.to_numeric(x[k].map(lambda v: None if is_missing(v) else v),errors="coerce")
    for k in cats:
        x[k]=x[k].map(lambda v: float("nan") if is_missing(v) else str(v))
    split=GroupShuffleSplit(n_splits=1,test_size=0.25,random_state=42)
    train,test=next(split.split(x,y,groups=df["subject_code"]))
    if y.iloc[train].nunique()!=2 or y.iloc[test].nunique()!=2:
        raise ValidationError("The grouped split lacks both classes; increase the synthetic dataset.")
    if any(x.iloc[train][k].isna().all() for k in features):
        raise ValidationError("A selected predictor is entirely missing in training data.")
    transforms=[]
    if numeric: transforms.append(("numeric",Pipeline([("impute",SimpleImputer(strategy="median")),("scale",StandardScaler())]),numeric))
    if cats: transforms.append(("category",Pipeline([("impute",SimpleImputer(strategy="most_frequent")),("encode",OneHotEncoder(handle_unknown="ignore"))]),cats))
    pipe=Pipeline([("preprocess",ColumnTransformer(transforms)),("model",LogisticRegression(max_iter=1000,random_state=42))])
    pipe.fit(x.iloc[train],y.iloc[train])
    pred=pipe.predict(x.iloc[test])
    # Majority-class comparator using training labels only.
    majority=int(y.iloc[train].mode().iloc[0])
    return {"train_rows":len(train),"test_rows":len(test),"train_subjects":df.iloc[train]["subject_code"].nunique(),
            "test_subjects":df.iloc[test]["subject_code"].nunique(),
            "overlapping_subjects":len(set(df.iloc[train]["subject_code"]) & set(df.iloc[test]["subject_code"])),
            "accuracy":float(accuracy_score(y.iloc[test],pred)),"balanced_accuracy":float(balanced_accuracy_score(y.iloc[test],pred)),
            "majority_accuracy":float(accuracy_score(y.iloc[test],[majority]*len(test))),
            "confusion_matrix":confusion_matrix(y.iloc[test],pred,labels=[0,1]).tolist(),
            "target":target,"predictors":features,"seed":42}
