import os
import sys
import subprocess
import kagglehub
import pydicom
import pandas as pd
from tqdm import tqdm

seed = 42

# Download latest version
path = kagglehub.competition_download('rsna-pneumonia-detection-challenge')
print("Path to competition files:", path)

# Read the class info file
class_info_file = os.path.join(path, 'stage_2_detailed_class_info.csv')
df = pd.read_csv(class_info_file)

# Randomly sample 100 rows from the dataset for demonstration purposes
sample_df = df.sample(n=100, random_state=seed).copy()
sample_df['PatientSex'] = 'Unknown'
sample_df['PatientAge'] = 'Unknown'

# Add the class label to the StudyDescription field of the DICOM files for the sampled files
input_paths = {}
for index, row in tqdm(sample_df.iterrows(), total=len(sample_df), desc="Adding class labels to DICOM files"):
    patient_id = row['patientId']
    class_label = row['class']
    dicom_file_path = os.path.join(path, 'stage_2_train_images', f'{patient_id}.dcm')
    dicom_data = pydicom.dcmread(dicom_file_path)
    dicom_data.StudyDescription = class_label
    dicom_data.save_as(dicom_file_path)
    input_paths[patient_id] = dicom_file_path
    sample_df.at[index, 'PatientSex'] = str(dicom_data.get('PatientSex', '')).strip() or 'Unknown'
    sample_df.at[index, 'PatientAge'] = str(dicom_data.get('PatientAge', '')).strip() or 'Unknown'

# Randomly sample 10 rows from each finding and 30 rows from the 'Normal' class
demo_df = pd.concat([
    sample_df[sample_df['class'] == 'Lung Opacity'].sample(n=10, random_state=seed),
    sample_df[sample_df['class'] == 'No Lung Opacity / Not Normal'].sample(n=10, random_state=seed),
    sample_df[sample_df['class'] == 'Normal'].sample(n=15, random_state=seed)
])

demo_df.to_csv('data/demo.csv', index=False)
print("Sampled class info saved to 'data/demo.csv'")

sampled_input_paths = list(sample_df['patientId'].map(input_paths))
demo_input_paths = list(demo_df['patientId'].map(input_paths))

# Upload each DICOM file to the PACS with the appropriate data origin and attributes values.
# The demo sampled files will have the attribute "demo=true".
subprocess.run(
    [sys.executable, "scripts/upload.py", *sampled_input_paths,
    "--forward", "--data-origin", "rsna-pneumonia-detection-challenge"],
    check=True,
)
subprocess.run(
    [sys.executable, "scripts/upload.py", *demo_input_paths,
    "--forward", "--data-origin", "rsna-pneumonia-detection-challenge", "--attributes", "demo=true"],
    check=True,
)