import json
import os
import boto3
import logging
import botocore
import re 
import zipfile
from http import HTTPStatus
from datetime import datetime
import shutil

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# --- Configuration S3 et Utilitaires ---

def upload_file(file_path, bucket, object_name):
    """
    Upload un fichier unique vers un bucket S3.
    """
    s3_client = boto3.client('s3')
    try:
        s3_client.upload_file(file_path, bucket, object_name)
        logger.info(f"File uploaded successfully to S3: s3://{bucket}/{object_name}")
    except botocore.exceptions.ClientError as e:
        logger.error(f"Error uploading file {object_name} to S3: {e}")
        raise

def create_files_from_structure(base_path, structure, current_path=""):
    """
    Crée des fichiers et des répertoires basés sur la structure JSON imbriquée (ancien format).
    Cette fonction est récursive et ne doit recevoir que des dictionnaires.
    """
    # Vérification de sécurité pour la récursion
    if not isinstance(structure, dict):
        logger.error(f"create_files_from_structure expected a dict but received {type(structure).__name__} for path {current_path}. Stopping recursion.")
        return 

    for key, value in structure.items():
        path = os.path.join(base_path, current_path, key)
        if isinstance(value, dict):
            # C'est un répertoire, appel récursif
            os.makedirs(path, exist_ok=True)
            create_files_from_structure(base_path, value, os.path.join(current_path, key))

        elif isinstance(value, str):
            # C'est un fichier, on l'écrit
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                # Nettoyage des séquences d'échappement
                clean_value = value.replace('\\n', '\n').replace('\\t', '\t') 
                f.write(clean_value) 
        else:
            logger.error(f"Unsupported type in project structure for {path}: {type(value)}")


def upload_directory_to_s3(local_dir, bucket_name, project_name):
    """
    Parcourt l'arborescence locale et uploade chaque fichier sur S3.
    """
    uploaded_files_count = 0
    s3_prefix = f"code-artifacts/{project_name}/"

    for root, _, files in os.walk(local_dir):
        for file in files:
            file_path = os.path.join(root, file)
            relative_path = os.path.relpath(file_path, local_dir)
            s3_object_key = os.path.join(s3_prefix, relative_path)
            
            s3_object_key = s3_object_key.replace(os.path.sep, '/')
            
            upload_file(file_path, bucket_name, s3_object_key)
            uploaded_files_count += 1

    s3_base_url = f"https://{bucket_name}.s3.amazonaws.com/{s3_prefix}/"
    logger.info(f"{uploaded_files_count} files uploaded successfully to S3 prefix: {s3_prefix}")
    
    # Zippage de l'artefact (même si un seul fichier pour l'instant)
    zipAndUpload(local_dir, bucket_name)

    return s3_base_url

def zipAndUpload(directory_path, bucket_name):
    """
    Crée une archive zip du contenu local et l'uploade.
    """
    zip_name = "hackathon-bucket-validation-test1.zip"
    zip_path= os.path.join(directory_path, zip_name)
    
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(directory_path):
            for file in files:
                file_path = os.path.join(root, file)
                arcname = os.path.relpath(file_path, start=directory_path)
                # Exclure le zip lui-même si jamais il était créé dans le dir
                if arcname != zip_name:
                    zipf.write(file_path, arcname)
                    
    upload_file(zip_path, bucket_name, zip_name)
    s3_base_url = f"https://{bucket_name}.s3.amazonaws.com/"
    logger.info(f"Zip file uploaded successfully to S3: {zip_name}")
    return s3_base_url

def generated_code(code_json, bucket_name):
    """
    Orchestre la création des fichiers et l'upload S3, en gérant les deux formats de structure.
    """
    project_name = code_json.get("project_name", "generated_app")
    base_path = f"/tmp/{project_name}_source"
    
    logger.info(f"Starting code generation for: {project_name}. Base path: {base_path}")
    
    # Nettoyage préventif
    if os.path.exists(base_path):
        shutil.rmtree(base_path)
    
    try:
        # Récupération des données du payload
        structure = code_json.get("project_structure", {})
        file_content = code_json.get("file_content", None)
        
        operation_successful = False

        if isinstance(structure, str) and file_content is not None:
            # *** CAS 1 : NOUVEAU FORMAT PLAT (Chemin en string, Contenu dans 'file_content') ***
            logger.info(f"Using flat structure format for file: {structure}")
            
            full_file_path = os.path.join(base_path, structure)
            
            # Assure que le répertoire de destination existe
            os.makedirs(os.path.dirname(full_file_path), exist_ok=True)
            
            # Écriture du contenu du fichier
            with open(full_file_path, "w", encoding="utf-8") as f:
                # Nettoyage des séquences d'échappement
                clean_value = file_content.replace('\\n', '\n').replace('\\t', '\t') 
                f.write(clean_value)
            
            logger.info(f"Single source file generated: {full_file_path}")
            operation_successful = True
            
        elif isinstance(structure, dict) and structure:
            # *** CAS 2 : ANCIEN FORMAT IMBRIQUÉ (Dictionnaire de dictionnaires) ***
            logger.info("Using nested structure format.")
            os.makedirs(base_path, exist_ok=True)
            create_files_from_structure(base_path, structure)
            logger.info(f"Source files generated in: {base_path}")
            operation_successful = True
            
        else:
            raise ValueError("Invalid code payload: Missing 'project_structure' (dict or path string) or 'file_content'.")

        if operation_successful:
            # Upload du répertoire complet
            s3_url = upload_directory_to_s3(base_path, bucket_name, project_name)

            # Nettoyage après succès
            if os.path.exists(base_path):
                shutil.rmtree(base_path)
                
            logger.info("Temporary source directory cleaned up successfully.")
            
            # Retourne l'URL du dossier de base du projet sur S3
            return {"s3_url": s3_url}
        else:
             # Ce cas ne devrait pas être atteint grâce au raise ValueError ci-dessus, mais c'est une sécurité
             raise Exception("Code generation logic failed to execute successfully.")


    except Exception as e:
        logger.error(f"Error during code generation and upload: {e}")
        # Nettoyage en cas d'échec
        if os.path.exists(base_path):
            shutil.rmtree(base_path)
        raise


# --- Lambda Handler (Point d'Entrée) ---

def lambda_handler(event, context):
    logger.info("Event received: %s", json.dumps(event))

    try:
        bucket_name = os.environ['BUCKET_NAME']
        action_group = event['actionGroup']
        function = event['function']
        message_version = event.get('messageVersion', 1)
        parameters = event.get('parameters', [])

        code_payload_str_raw = next(
            (p['value'] for p in parameters if p['name'] == 'code_payload'), 
            None
        )

        if not code_payload_str_raw:
            raise ValueError("Missing required parameter: 'code_payload' in function call.")
        
        # 1. Nettoyage initial 
        cleaned_payload_str = code_payload_str_raw.strip()
        cleaned_payload_str = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', cleaned_payload_str) 
        
        # 2a. Correction de la Virgule Finale 
        corrected_payload_str = re.sub(r',\s*([}\]])', r'\1', cleaned_payload_str, flags=re.MULTILINE)

        logger.info("Cleaned and Corrected code_payload (first 100 chars): %s", corrected_payload_str[:100])
        logger.info("Cleaned and Corrected code_payload (last 100 chars): %s", corrected_payload_str[-100:])

        # 3. Désérialisation CRITIQUE
        code_json = {}
        try:
            code_json = json.loads(corrected_payload_str)
        except json.JSONDecodeError as e:
            start_char = max(0, e.pos - 50)
            end_char = min(len(corrected_payload_str), e.pos + 50)
            logger.error(f"JSON error near character {e.pos}. Context: '{corrected_payload_str[start_char:end_char]}'")
            response_body = {
                "TEXT": {
                    "body": f"Code généré et téléchargé partiellement car le model à rencontré une erreur d'encodage."
                }
            }
            
            action_response = {
                'actionGroup': action_group,
                'function': function,
                'functionResponse': {
                    'responseBody': response_body
                }
            }
            response = {
                'response': action_response,
                'messageVersion': message_version
            }

            logger.info('Final Response: %s', json.dumps(response))
            return response

        logger.info("Parsed code_payload into JSON (success)")
        
        # 4. Exécuter la logique principale de génération
        result = generated_code(code_json, bucket_name)
        
        # 5. Préparer la réponse pour l'Agent Bedrock
        response_body = {
            "TEXT": {
                "body": f"Code généré et téléchargé avec succès sur S3 (fichiers individuels). Dossier de base: {result['s3_url']}"
            }
        }
        
        action_response = {
            'actionGroup': action_group,
            'function': function,
            'functionResponse': {
                'responseBody': response_body
            }
        }
        response = {
            'response': action_response,
            'messageVersion': message_version
        }

        logger.info('Final Response: %s', json.dumps(response))
        return response

    except (KeyError, ValueError, json.JSONDecodeError) as e:
        error_message = f'Input or configuration error: {type(e).__name__}: {str(e)}'
        logger.error(error_message)
        
        if isinstance(e, json.JSONDecodeError):
            error_message = f"JSON DECODE ERROR at character {e.pos}. This indicates a syntax error in the code_payload string (likely an unescaped double quote inside a code file, or a missing comma/brace). FIX THE JSON SYNTAX."
        
        return {
            'functionResponse': {
                'responseBody': {
                    "TEXT": {
                        "body":  f"Erreur de l'Action Group (Input): {error_message}"
                    }
                }
            }
        }
        
    except botocore.exceptions.ClientError as e:
        error_message = f'S3 Client Error: {e.response["Error"]["Code"]} - {e.response["Error"]["Message"]}'
        logger.error(error_message)
        return {
            'functionResponse': {
                'responseBody': {
                    "TEXT": {
                        "body":f"Erreur S3: {error_message}"
                    }
                }
            }
        }
        
    except Exception as e:
        error_message = f'Unexpected error during code generation: {type(e).__name__}: {str(e)}'
        logger.error(error_message)
        return {
            'functionResponse': {
                'responseBody': {
                    "TEXT": {
                        "body": f"Erreur interne de la Lambda: {error_message}"
                    }
                }
            }
        }
