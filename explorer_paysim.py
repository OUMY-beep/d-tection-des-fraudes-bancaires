import pandas as pd


df = pd.read_csv("paysim.csv")

print("Premieres transactions")
print(df.head())

print("\nNombre de lignes et de colonnes")
print(df.shape)

print("\nTypes de variables")
print(df.dtypes)

print("\nNombre de transactions normales et frauduleuses")
print(df["isFraud"].value_counts())

print("\nPourcentages de chaque classe")
print(df["isFraud"].value_counts(normalize=True) * 100)

print("\nFraudes par type de transaction")
print(pd.crosstab(df["type"], df["isFraud"]))
